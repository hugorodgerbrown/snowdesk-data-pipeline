/*
 * static/js/map.js — MapLibre client for the /map/ page.
 *
 * Extracted from DO_NOT_ADD/snowdesk_map_preview.html so the same script
 * can later be embedded on the homepage. Endpoint URLs are read from
 * data-* attributes on the #map element — Django renders them through
 * {% url %}, keeping route names as the single source of truth.
 *
 * Data flow at load time:
 *   1. Read endpoint URLs from the #map element's data-* attributes.
 *   2. Fetch regions GeoJSON, today's ratings, and resorts in parallel.
 *   3. Merge the three into per-feature rating state so the fill layer
 *      can colour each region via a MapLibre ``match`` expression.
 *   4. Wire up click interactions (region select/deselect, markers, pins).
 *
 * SNOW-610: this file used to be all of the above PLUS eleven other
 * surfaces — 9,192 lines. It is now the boot IIFE alone, and the surfaces
 * are the files below. The split followed seams the file already had, so
 * every one of them is a verbatim move.
 *
 * Load order is a real constraint, not a convention. These are classic
 * scripts sharing one global lexical scope: a top-level `let`/`const` is
 * readable from a later script as a bare identifier, but is in the
 * temporal dead zone until its own script has run. Every IIFE here runs at
 * parse time. So declarations load before this file, and surfaces after —
 * exactly the order they had when they were one file. `map.html` carries
 * the tags in this order:
 *
 *   map_state.js              MAP, FEATURE_BY_*, COUNTRY_STATE,
 *                             the storage keys, MAP_STRINGS, and
 *                             window.snowdeskMapState — the channel modules
 *                             OUTSIDE this set must use (see its header).
 *   map_basemap_downloads.js  pinned-cache probes, the downloaded-area
 *                             records, the byte budget and eviction,
 *                             failure toasts, the progress grid,
 *                             runPinnedDownload.
 *   map_shared.js             INT_TO_RATING, the date helpers, the
 *                             localStorage trio, getSeasonRatings,
 *                             fetchBulletinGroupingsForDate,
 *                             repaintRegionsForDate.
 *   map.js                    <- you are here: boot, style/overlay install,
 *                             region select, popups, markers, search.
 *   map_scrubber.js           season scrubber and ?d= sync.
 *   map_legend.js             the two-tier legend card (+ map_legend_core.js).
 *   map_timelapse.js          playback transport.
 *   map_basemap_picker.js     basemap popover and setStyle.
 *   map_region_download.js    per-region download roundel.
 *   map_custom_download.js    custom-area framing overlay.
 *   map_geolocate.js          locate-me roundel.
 *   map_season_ribbon.js      danger ribbon and region readout.
 */


(function () {
  'use strict';

  // Debug mode. Activate with ?debug=1 in the URL, or press 'd' while
  // the page is focused. Exposes region IDs in the drawer and on the map.
  let DEBUG = new URLSearchParams(location.search).has('debug');

  const mapEl = document.getElementById('map');
  const REGIONS_URL         = mapEl.dataset.regionsUrl;
  const MAJOR_REGIONS_URL   = mapEl.dataset.majorRegionsUrl;
  const SUB_REGIONS_URL     = mapEl.dataset.subRegionsUrl;
  const RESORTS_GEOJSON_URL = mapEl.dataset.resortsGeojsonUrl;
  const RESORTS_URL       = mapEl.dataset.resortsUrl;
  // SNOW-323: Bulletin groupings URL — single-date endpoint (?d=YYYY-MM-DD).
  // Fetched one settled day at a time and memoised per date (see
  // fetchBulletinGroupingsForDate at module scope).
  const BULLETIN_GROUPINGS_URL = mapEl.dataset.bulletinGroupingsUrl || null;
  // SNOW-414: per-user favourites GeoJSON — only rendered when eligible
  // (flag active + authenticated); anonymous/ineligible requests must never
  // fetch this endpoint (it 403s, and there's nothing to show anyway).
  const FAVOURITES_URL = mapEl.dataset.favouritesUrl || null;
  const FAVOURITES_ELIGIBLE = mapEl.dataset.favouritesEligible === 'true';
  // SNOW-419: community-reports GeoJSON — public, anonymised data, so
  // "eligible" here means only "the flag is on" (no per-user auth gate,
  // unlike favourites).
  const COMMUNITY_REPORTS_URL = mapEl.dataset.communityReportsUrl || null;
  const COMMUNITY_REPORTS_ELIGIBLE = mapEl.dataset.communityReportsEligible === 'true';
  // SNOW-761: the Weather overlay's data endpoint. ONE feed, anchored on
  // Location, filtered server-side by Location.objects.public() — public
  // data like community reports, so there is no eligibility attribute to
  // pair with it.
  const WEATHER_URL = mapEl.dataset.weatherUrl || null;
  // SNOW-687: per-user saved-routes GeoJSON — eligibility was an
  // authenticated user (the endpoint 403s for anyone else, and there is
  // nothing to draw), so this is gated the same way as favourites rather
  // than as the two public layers above.
  //
  // SNOW-764 widened it: a visitor holding a followed share link is
  // eligible too, and the payload they get is the shared route alone. That
  // is what makes the ?route_share deep link work signed out — the layer
  // has to be fetchable before there is anything to fly to.
  const ROUTES_URL = mapEl.dataset.routesUrl || null;
  const ROUTES_ELIGIBLE = mapEl.dataset.routesEligible === 'true';
  // SNOW-1731: every trip's line at rest, drawn by the routes overlay beside
  // the routes. Emitted for a signed-in reader alone: a session holding a
  // share has no trips.
  const TRIP_LINES_URL = mapEl.dataset.tripLinesUrl || null;
  // SNOW-764: the shared-route popup's Save. Three values, because the
  // control has three states — post here, or send them to sign in first.
  // Templated on __TOKEN__ rather than a uuid: a pending feature carries
  // the share token and deliberately no uuid (apps/routes/views.py).
  const ROUTE_CLAIM_URL_TEMPLATE = mapEl.dataset.routeClaimUrlTemplate || null;
  // SNOW-1542: a route carried over from the GPX Explorer saves to its own
  // endpoint (the claim reads the session, so it names nothing), and its
  // signed-out link comes back to /map/?route_upload=1. Which of the two
  // Saves a pending feature gets is pwaRouteUploadCore.saveUrlsFor's.
  const ROUTE_UPLOAD_CLAIM_URL = mapEl.dataset.routeUploadClaimUrl || null;
  const ROUTE_UPLOAD_SIGNIN_URL = mapEl.dataset.routeUploadSigninUrl || null;
  const ROUTES_UPLOAD_ELIGIBLE = mapEl.dataset.routesUploadEligible === 'true';
  // SNOW-828: where a ``?trip=`` / ``?trip_share=`` arrival fetches its
  // geometry from. Keyed by the identifier space each parameter carries, so
  // ``pwaTripDeepLinkCore.endpointFor`` can pick one without knowing which
  // parameter it read. Unconditional — both endpoints scope themselves, and
  // the map has no trips overlay whose eligibility these would gate.
  const TRIP_ROUTE_URL_TEMPLATES = Object.freeze({
    uuid: mapEl.dataset.tripRouteUrlTemplate || null,
    token: mapEl.dataset.tripShareRouteUrlTemplate || null,
    // SNOW-1733: a line's own link (`?line=<token>`).
    line: mapEl.dataset.lineRouteUrlTemplate || null,
  });
  const ROUTES_SIGNIN_URL = mapEl.dataset.routesSigninUrl || null;
  // SNOW-978: the terrain filter's class-tile template and its gate —
  // settings.TERRAIN_CLASS_TILE_URL being configured. The template is
  // emitted only for an eligible page, so both have to be present.
  const TERRAIN_CLASS_TILE_URL = mapEl.dataset.terrainClassTileUrl || null;
  // SNOW-1728: the steepest-ground-within-40-m tiles' template
  // (settings.TERRAIN_MSA_TILE_URL), or null while it is not set, which rates
  // every slope by itself.
  const TERRAIN_MSA_TILE_URL = mapEl.dataset.terrainMsaTileUrl || null;
  const TERRAIN_FILTER_ELIGIBLE =
    mapEl.dataset.terrainFilterEligible === 'true' && !!TERRAIN_CLASS_TILE_URL;
  // The problem-terrain layer ("Sync with map terrain"). SNOW-1374 put it
  // behind a waffle flag; SNOW-1377 took the flag off, so it is offered
  // wherever the terrain tiles are (data-problem-terrain-enabled follows
  // terrain_filter_eligible).
  const PROBLEM_TERRAIN_ENABLED =
    TERRAIN_FILTER_ELIGIBLE && mapEl.dataset.problemTerrainEnabled === 'true';
  // swisstopo's ski-touring routes (ch.swisstopo-karto.skitouren): a raster
  // of the SAC/swisstopo winter routes, drawn from z10 inside Switzerland.
  // Gated with draw mode behind the route_drawing flag, whose guide it is.
  const SKI_ROUTES_ELIGIBLE = mapEl.dataset.skiRoutesEligible === 'true';
  // SNOW-1394: the map's Conditions switch (on is ``dated``, off is
  // ``terrain``), behind the map_modes flag. Read HERE, before a single
  // layer is installed, so a page opened on ?mode=terrain paints its first
  // frame without the Conditions layers rather than drawing them and then
  // taking them away. Since SNOW-1586 Conditions on holds nothing: the map
  // is always the terrain. Every install below
  // asks ``modeSuppressed`` for its initial visibility, and so do
  // ski_tours.js and rest_zones.js, through window.pwaMapModeState;
  // map_mode.js drives the changes after boot through the setSuppressed
  // hooks. Without the flag (or the core) nothing is held.
  const MAP_MODE_CORE = self.pwaMapModeCore || null;
  const MAP_MODES_ENABLED = mapEl.dataset.mapModesEnabled === 'true' && !!MAP_MODE_CORE;
  /**
   * The keys the mode is currently holding off the map: Conditions' own
   * while it is off (pwaMapModeCore.ONLY_IN). A Set of ``overlayState`` keys (plus
   * ``l3``), never a copy of any preference: what is drawn is the
   * preference AND-ed with "not in here".
   *
   * @type {Set<string>}
   */
  const modeSuppressedKeys = new Set();
  let bootMode = 'dated';
  if (MAP_MODES_ENABLED) {
    let storedMode = null;
    try { storedMode = localStorage.getItem(MAP_MODE_CORE.STORAGE_KEY); } catch (_) { /* private mode */ }
    // SNOW-1754: the phone's bar has no Conditions switch, so nothing may
    // be held there. Asked here, so the first frame has the day's layers.
    bootMode = MAP_MODE_CORE.readMode(location.search, storedMode, !!self.pwaPhoneTabsCore?.inGate());
    for (const key of MAP_MODE_CORE.suppressedIn(bootMode)) modeSuppressedKeys.add(key);
  }
  // SNOW-1449: the view, flat or 3-D (map_view_core.js), beside the mode.
  // Either mode can be drawn in 3-D (SNOW-1452), by map_view_3d.js for a reader in the
  // map_3d flag (#map[data-map-view-enabled]), with or without map_modes since
  // SNOW-1451: without it, the map's one dated view. Read here because
  // the view decides the boot basemap (swisstopo winter in 3-D) and the
  // boot camera (a flat boot is never tilted), both below; the coverage
  // half of the boot rule waits for the camera. Nothing about the view is
  // stored, so a bare /map/ always opens flat. Without the core every
  // reader is flat, as before.
  const MAP_VIEW_CORE = self.pwaMapViewCore || null;
  const MAP_VIEW_ENABLED = !!MAP_VIEW_CORE && mapEl.dataset.mapViewEnabled === 'true';
  let bootView = MAP_VIEW_ENABLED ? MAP_VIEW_CORE.readView(location.search) : 'flat';
  /**
   * Whether the mode is holding an overlay off the map.
   *
   * @param {string} key An ``overlayState`` key, or ``l3``.
   * @returns {boolean}
   */
  const modeSuppressed = (key) => modeSuppressedKeys.has(key);
  /**
   * Whether an overlay's layers should be visible: the reader has it on and
   * the mode is not holding it off. Reads ``overlayState`` (declared below;
   * only ever called after it is), never writes it.
   *
   * @param {string} key An ``overlayState`` key.
   * @returns {boolean}
   */
  const overlayDrawn = (key) => !!overlayState[key] && !modeSuppressed(key);
  // SNOW-1294: SAC's summits and huts as search rows, read once on the
  // first focus of search. Emitted only for an eligible page: picking one
  // opens the ski-touring layer's tours list, which no other page has.
  const SKI_SUMMITS_URL = (SKI_ROUTES_ELIGIBLE && mapEl.dataset.skiSummitsUrl) || null;
  // SNOW-1608: the listed places — villages staff added without curating
  // them into a resort — as search rows, read once on the first focus too.
  const PLACES_URL = mapEl.dataset.placesUrl || null;

  // SNOW-672: marker tints, in one place. MapLibre paint properties cannot
  // reference a CSS custom property, so this literal is the JS side of
  // --color-marker-favourite in src/css/main.css (a field report's family
  // colours live in community_reports_core.js, SNOW-1290). Change one, change the other — the map legend in
  // _map_embed.html reads the tokens, so a drift shows up as a legend that
  // disagrees with the map.
  const MARKER_FAVOURITE_COLOUR = '#1a73e8';
  // A resort's dot. Not a token: its legend swatch is drawn inline in
  // _map_embed.html. A pinned resort's dot takes MARKER_FAVOURITE_COLOUR
  // instead (SNOW-1229).
  const RESORT_PIN_COLOUR = '#1a1a1a';
  // Hoist to module scope so fetchBulletinGroupingsForDate() (defined before
  // the IIFE) can reach the URL that was read from the DOM here.
  BULLETIN_GROUPINGS_URL_MODULE = BULLETIN_GROUPINGS_URL;
  // SNOW-239: Hand the ratings URL to module scope so the timelapse and
  // scrubber IIFEs (defined further down in this file) can share one
  // full-season fetch via getSeasonRatings().
  RATINGS_URL = mapEl.dataset.ratingsUrl;
  // SNOW-1529: the sub-levels feed, read by getSeasonSubdivisions().
  RATING_SUBDIVISIONS_URL = mapEl.dataset.ratingSubdivisionsUrl || null;
  // SNOW-895: `REGION_SUMMARY_URL_TEMPLATE` was read here, for the region
  // popup this file no longer has. SNOW-1173 then retired the chip panel
  // that was the attribute's last reader, and the attribute with it.

  // SNOW-660: ``bootDateKey`` — min(today, seasonEnd), SNOW-236's cold-open
  // date — used to live here, and every date-consuming path fell back to it
  // when nothing had been chosen. That fallback is what made a cold boot
  // paint a day nobody asked for: the map opened coloured for a date it had
  // picked itself, with nothing on screen naming it. Off season, where that
  // date can carry a rating for a single region, the result was one coloured
  // polygon and no explanation.
  //
  // The one answer to "which day" is now ``currentDisplayedDate`` (declared
  // further down, seeded via ``readDisplayDate()`` and kept current by
  // ``snowdesk:date-changed``), and ``null`` means no day is known at all.
  // Nothing reconstructs a substitute — a path with no date paints nothing
  // rather than guessing.
  //
  // SNOW-793 gave that seed a default again, and the distinction from the
  // removed ``bootDateKey`` is the whole point: the default is TODAY, read
  // from the server-rendered ``data-today``, never the last day carrying a
  // rating. Today is nameable and #map-date-ribbon names it; the date this
  // block is about was neither. ``null`` is now only reachable where the
  // scrubber is absent or its ``data-today`` is malformed, and every path
  // below still treats it as "paint nothing".

  // SNOW-58: Basemap layer picker — resolve the active style URL.
  //
  // The catalogue is rendered server-side as an in-DOM <ul role="menu">
  // of menuitemradio buttons, each carrying ``data-basemap-key`` and
  // ``data-basemap-url``. The user's last choice is persisted under
  // localStorage[BASEMAP_STORAGE_KEY]; if it names a key still in the
  // catalogue we use it, otherwise we fall back to data-default-basemap-key
  // (env-resolved server-side from settings.BASEMAP). The popover wiring
  // lives in basemapPickerInit() at the bottom of this file; the
  // ``style.load`` handler inside the main IIFE re-installs the regions
  // source + layers when MAP.setStyle() loads a new style.
  const basemapMenu = document.getElementById('basemap-menu');
  const BASEMAP_OPTIONS = {};
  if (basemapMenu) {
    for (const btn of basemapMenu.querySelectorAll('.basemap-menu-item')) {
      BASEMAP_OPTIONS[btn.dataset.basemapKey] = btn.dataset.basemapUrl;
    }
  }
  const DEFAULT_BASEMAP_KEY = mapEl.dataset.defaultBasemapKey;
  const storedBasemapKey = readStorage(BASEMAP_STORAGE_KEY);
  const layerExplainerRequested = new URLSearchParams(window.location.search).get('layers') === 'exploded';
  const preferredBasemapKey = (storedBasemapKey && BASEMAP_OPTIONS[storedBasemapKey])
    ? storedBasemapKey
    : DEFAULT_BASEMAP_KEY;
  // The row the picker shows selected. SNOW-1449: in 3-D the reader's own
  // choice stays selected (its rows are disabled there), and the basemap
  // actually drawn is decided with the camera, below (initialBasemapKey).
  const checkedBasemapKey = layerExplainerRequested ? 'swisstopo_winter' : preferredBasemapKey;
  // SNOW-483: true once the native basemap style has failed to load (offline)
  // and the inline fallback background (buildFallbackStyle, below) is active.
  // Shared with the ``online`` recovery listener and the ``styledata``
  // flag-clear, both registered after the Map is constructed.
  let basemapFallbackActive = false;
  // Mark the active radio so the popover renders in the right state on
  // first paint, before basemapPickerInit binds its click handlers.
  //
  // Selected POSITIVELY, by the data attribute that makes a row a basemap
  // radio. This used to exclude the SNOW-59 overlay checkboxes instead
  // (``:not(.basemap-menu-item--overlay)``), which was the same set for as
  // long as the menu held only radios and checkboxes — but SNOW-588 added a
  // third kind, a plain ``role="menuitem"`` action row, and exclusion
  // silently swept it in and gave it an ``aria-checked`` state that means
  // nothing on a menuitem. Overlay checkboxes still own their own state,
  // applied below from ``overlayState``.
  if (basemapMenu) {
    for (const btn of basemapMenu.querySelectorAll(
      '.basemap-menu-item[data-basemap-key]',
    )) {
      btn.setAttribute(
        'aria-checked',
        btn.dataset.basemapKey === checkedBasemapKey ? 'true' : 'false',
      );
    }
  }

  // SNOW-484: tell the SW which cross-origin basemap origins are safe to
  // opportunistically cache (vector tiles, sprites, glyphs), so a
  // previously-browsed area still renders offline. A service worker has
  // no DOM, so it cannot read data-basemap-url itself (see
  // static/js/sw.js's 'register-basemap-origins' message handler) — this
  // is the one-way handoff. Every basemap in the picker is included, not
  // just the active one, so switching basemap mid-session is covered
  // too; the ``.basemap-menu-item`` selector above also matches the
  // overlay checkboxes, which carry no ``data-basemap-url``, hence the
  // truthy filter below.
  //
  // Guard on the truthy value, not ``'serviceWorker' in navigator``: the
  // e2e SW-stripping helpers define the property with ``value: undefined``
  // (so the key is present but the value is nullish), and dereferencing
  // ``navigator.serviceWorker.ready`` would throw and abort map init.
  // SNOW-843: assigned inside the service-worker block below, and called
  // from the `style.load` hook once the map exists — declared out here
  // because those two are in the same scope but not the same block, and a
  // page with no service worker must still be able to call it harmlessly.
  let learnBasemapTileOrigins = () => {};

  if (navigator.serviceWorker) {
    // SNOW-843: these are the origins of the style DOCUMENTS, and a style's
    // TILES are very often served from somewhere else entirely — swisstopo
    // publishes its styles on `vectortiles.geo.admin.ch` and its tiles on
    // `vectortiles0-4.geo.admin.ch`, five origins none of which appear
    // anywhere in the catalogue. Every swisstopo tile was therefore
    // classified 'unclassified' by the worker and never opportunistically
    // cached at all: the passive half of offline basemap rendering simply
    // did not exist for that basemap. The set below is the SEED; the live
    // style's own resolved tile URLs join it via `learnBasemapTileOrigins`
    // once MapLibre has settled (see the `style.load` hook further down).
    const basemapOrigins = new Set(
      Object.values(BASEMAP_OPTIONS)
        .filter((url) => typeof url === 'string' && url)
        .map((url) => new URL(url).origin)
        // SNOW-978: the class tiles are fetched from the page, so the worker
        // caches them only if their origin is on this list. No basemap entry
        // supplies tiles.snowdesk-data.info, so it is seeded here. They are
        // not a basemap, but they are the same KIND of thing to the service
        // worker: cross-origin tiles whose opportunistic caching is what lets
        // previously-browsed terrain still paint offline — the terrain
        // filter, and with it the slope layer (SNOW-1073), which is most
        // wanted exactly where the signal goes.
        .concat(
          TERRAIN_FILTER_ELIGIBLE
            ? [new URL(TERRAIN_CLASS_TILE_URL, window.location.href).origin]
            : [],
        )
        // SNOW-1728: and the steepest-ground-within-40-m tiles, the same way.
        .concat(
          TERRAIN_FILTER_ELIGIBLE && TERRAIN_MSA_TILE_URL
            ? [new URL(TERRAIN_MSA_TILE_URL, window.location.href).origin]
            : [],
        )
        // SNOW-1460: the winter map past the border draws OpenFreeMap's
        // tiles through `osmclip://`, whose worker fetches them; the source
        // names only the protocol (origin "null"), so the live style cannot
        // teach the worker this host, and the catalogue holds it only while
        // an OpenFreeMap row is on the picker. Seeded from the TileJSON the
        // worker reads, which serves its tiles from the same origin.
        .concat(
          mapEl.dataset.osmStyleUrl
            ? [new URL(mapEl.dataset.osmStyleUrl, window.location.href).origin]
            : [],
        ),
    );
    const registerBasemapOrigins = (registration) => {
      const origins = [...basemapOrigins];
      const target = registration && registration.active;
      if (target) {
        target.postMessage({ type: 'register-basemap-origins', origins: origins });
      }
      // SNOW-487: also mirror the allowlist into the durable meta:app
      // store, so a service worker that gets idle-terminated and later
      // restarted for a fresh 'fetch' event (an empty in-memory
      // _basemapOrigins) can rehydrate it from IndexedDB instead of
      // wrongly falling back to network-only for a previously-cached
      // area. Best-effort and non-blocking, matching the same
      // window.pwaDb guard idiom as static/js/pwa_offline.js's
      // persistMeta() — must never throw or delay basemap registration
      // when IndexedDB is unavailable (private mode, Reset Required).
      if (window.pwaDb && typeof window.pwaDb.put === 'function') {
        try {
          window.pwaDb
            .put('meta:app', { key: 'basemap.origins', value: origins })
            .catch(() => {});
        } catch (_err) {
          // Ignore — persistence is best-effort.
        }
      }
    };

    /**
     * Re-send the allowlist, from wherever this is called.
     *
     * @returns {void}
     */
    const reRegisterBasemapOrigins = () => {
      navigator.serviceWorker
        .getRegistration()
        .then(registerBasemapOrigins)
        .catch(() => {});
    };

    // SNOW-843: fold in the origins the LIVE style actually fetches from —
    // every vector source's resolved tile URLs (`map.getSource(id).tiles`,
    // which is what `activeBasemapTileSources` reads), plus the sprite and
    // glyph URLs, which are equally cross-origin and equally needed for a
    // basemap to render offline.
    //
    // Accumulated rather than replaced: switching basemap must not revoke
    // the previous one's origins, or panning back over ground cached under
    // it would stop being served. The set is bounded by the catalogue —
    // a handful of hosts per basemap — and the worker replaces its whole
    // allowlist from each message, so the union has to be sent every time.
    //
    // Only re-registers when the set actually GREW: this runs once per
    // style load, and a message that changes nothing is one the worker
    // still has to process.
    learnBasemapTileOrigins = (liveMap) => {
      if (!liveMap || typeof liveMap.getStyle !== 'function') return;
      let style;
      try {
        style = liveMap.getStyle();
      } catch (_err) {
        // A style mid-swap can throw rather than answer — the next load
        // calls this again.
        return;
      }
      if (!style) return;
      const before = basemapOrigins.size;
      const remember = (url) => {
        if (typeof url !== 'string' || !url) return;
        try {
          const parsed = new URL(url, window.location.href);
          // SNOW-978: a custom-protocol source (terrainfilter://) has the
          // opaque origin "null"; the worker never sees those requests.
          if (parsed.protocol === 'http:' || parsed.protocol === 'https:') {
            basemapOrigins.add(parsed.origin);
          }
        } catch (_err) {
          // A template with a placeholder where the host goes is not a
          // URL we can read an origin from; nothing to record.
        }
      };
      for (const sourceId of Object.keys(style.sources || {})) {
        const runtime = liveMap.getSource(sourceId);
        const tiles = (runtime && runtime.tiles) || style.sources[sourceId].tiles;
        if (Array.isArray(tiles)) tiles.forEach(remember);
      }
      remember(typeof style.sprite === 'string' ? style.sprite : null);
      remember(style.glyphs);
      if (basemapOrigins.size !== before) reRegisterBasemapOrigins();
    };

    // SNOW-843: and seed from what the last session learned, before this
    // one's style has had a chance to settle. Without it, boot overwrites
    // the durable row with the catalogue-only seed, and a device that comes
    // up OFFLINE — where the style document cannot load, so no tile origin
    // is ever learned — spends the whole session with its tile origins
    // unclassified. A stale origin surviving a catalogue change is the
    // accepted cost: the allowlist only permits caching, and nothing on the
    // page requests a basemap that is no longer offered.
    if (window.pwaDb && typeof window.pwaDb.get === 'function') {
      try {
        window.pwaDb
          .get('meta:app', 'basemap.origins')
          .then((row) => {
            const stored = Array.isArray(row && row.value) ? row.value : [];
            const before = basemapOrigins.size;
            for (const origin of stored) {
              if (typeof origin === 'string' && origin) basemapOrigins.add(origin);
            }
            if (basemapOrigins.size !== before) reRegisterBasemapOrigins();
          })
          .catch(() => {});
      } catch (_err) {
        // Ignore — the seed above stands on its own.
      }
    }

    navigator.serviceWorker.ready.then(registerBasemapOrigins).catch(() => {});
    // .ready resolves once the registration has an *active* worker, but on
    // the very first visit that worker is not yet *controlling* this page
    // (it takes over on the next navigation). Re-send on controllerchange
    // so a freshly activated worker — the first-install case, and after any
    // update — learns the allowlist promptly, without a full page reload.
    navigator.serviceWorker.addEventListener('controllerchange', () => {
      reRegisterBasemapOrigins();
    });
  }

  // SNOW-59: EAWS region overlay layers — three tiers stacked above
  // the basemap. L1 (Major) and L2 (Sub) are outline-only line layers;
  // L4 (Micro) is the data-bearing choropleth and defaults to visible.
  // Visibility is user-driven via the basemap picker popover and
  // persisted in localStorage; the ``style.load`` handler re-applies
  // it after a basemap swap.
  // Keys: the module-scope OVERLAY_STORAGE_KEY above.
  // L4 defaults to visible: hiding it leaves only the basemap and any
  // active overlay tiers, which is intended. Resorts are not an overlay at
  // all (SNOW-1504): the reader's saved resorts and the one they asked for
  // are drawn, and nothing switches them
  // (docs/decisions/resorts-are-not-a-map-layer.md).
  // SNOW-414: favourites defaults ON — a user's own saved pins should be
  // visible without an extra toggle-hunt.
  // SNOW-1290: community_reports defaults ON ("On the ground") — the
  // layer is only worth anything if people see it, and with the day-based
  // window it is a few pins, not a pile. SNOW-419 had it off.
  // SNOW-687: routes defaults OFF too, and deliberately NOT like
  // favourites even though both are the signed-in user's own data: a GPX
  // track is visually far heavier than a pin, so it is opt-in.
  //
  // SNOW-645 review: 'downloaded' used to be a key here, a togglable
  // layers-menu row like every other overlay — persisted, seeded on boot
  // and after every basemap swap same as the rest. It is gone from this
  // object entirely now: the downloaded-tiles overlay is no longer that
  // kind of overlay at all, it is governed by downloadedOverlayVisible
  // below instead — Hugo's report was that switching basemap while it was
  // on left its layers-menu dot permanently grey and unclickable, because
  // "any tile pinned under the ACTIVE template" is inherently per-basemap
  // and the row gave no way to say that. A second report, once the first
  // fix bound visibility to the "Manage downloads" sheet being open, was
  // that a bottom-docked full-width mobile sheet then covered the very
  // squares it drew — see downloadedOverlayVisible's own comment for the
  // shape this settled on instead.
  //
  // SNOW-656: 'l4' means the micro-region BOUNDARY and its label alone now —
  // the choropleth it used to carry with them lives behind 'bulletins', a
  // separate row. Both default on, so the map opens exactly as it did.
  // 'bulletins' is the user's PREFERENCE; what is actually painted is that
  // AND-ed with any active suppression, held in bulletinsVisibility below.
  const overlayState = {
    l1: false, l2: false, l4: true, bulletins: true,
    favourites: true, community_reports: true,
    // SNOW-761: weather defaults OFF — a layer of
    // condition symbols over every station is an opt-in, not the state the
    // map should open in for someone who came to read danger ratings.
    weather: false,
    routes: false,
    // SNOW-1742: the reader's recordings on the date row's day ("Your
    // season", in Conditions). On by default; seeded below.
    your_season: false,
    // SNOW-978: off by default. It paints whole tracts of ground rather
    // than discrete features — in its slope mode (SNOW-1073), a second
    // full-screen colour scheme under the danger ratings — so opening the
    // map with it on would greet a visitor who came to read the ratings
    // with terrain. window.pwaTerrainFilter is its one writer.
    terrain_filter: false,
    // "Sync with map terrain": ON by default (SNOW-1377, seeded below) — it
    // is the bulletin drawn on the ground, not a second colour scheme the
    // reader chose. window.pwaBulletinTerrain is its one writer.
    problem_terrain: false,
    // SNOW-1185: regions no provider has ever rated stay off the map unless
    // asked for — see applyCountryFilters.
    unsupported: false,
    // ON by default (seeded below) — see OVERLAY_STORAGE_KEY.ski_tours.
    ski_tours: false,
    ski_summits: false,
    // SNOW-1384: off by default (seeded below); window.pwaRestZones is its
    // one writer.
    rest_zones: false,
  };

  // SNOW-656: the Bulletins row's live state — the persisted preference plus
  // whatever is currently suppressing it (resort-edit mode; the downloads
  // overlay no longer does, see showDownloadedOverlay). Reassigned wholesale
  // by the transitions in static/js/layer_visibility_core.js, which are pure;
  // every write is followed by applyBulletinsVisibility() so the map and both
  // toggles cannot drift from it. Seeded below, once overlayState has been
  // read out of localStorage.
  const BULLETINS_CORE = self.pwaLayerVisibilityCore;
  let bulletinsVisibility = BULLETINS_CORE.create(overlayState.bulletins);
  /**
   * A fresh Bulletins state for a preference, carrying Terrain mode's
   * suppression when the mode is holding the bulletins off (SNOW-1394).
   *
   * @param {number} preference The stored step.
   * @returns {object} A ``pwaLayerVisibilityCore`` state.
   */
  const createBulletinsVisibility = (preference) => {
    const state = BULLETINS_CORE.create(preference);
    return modeSuppressed('bulletins')
      ? BULLETINS_CORE.suppress(state, BULLETINS_CORE.SUPPRESSION.MAP_MODE)
      : state;
  };
  bulletinsVisibility = createBulletinsVisibility(overlayState.bulletins);

  // The downloaded-areas overlay's own state. Read by installRegionsLayers
  // (initial layout.visibility), refreshDownloadedOverlay, and
  // window.pwaDownloadedOverlay.isEnabled() (the layers menu's own row
  // seeds its aria-checked from this, not from a flag of its own, so the
  // two can never drift); written only by show()/hide() on
  // window.pwaDownloadedOverlay, which persist it alongside.
  //
  // PERSISTED, reversing SNOW-645's session-scoped inspection mode — see
  // OVERLAY_STORAGE_KEY.downloads in map_state.js for why, and for why the
  // key is a new name rather than SNOW-570's. It is still NOT a key of
  // overlayState: that object's boot loop and its basemap-swap re-seed
  // drive layer visibility through the install functions, and this overlay's
  // two layers are installed from this variable directly. Keeping it out of
  // overlayState is also what keeps a basemap swap from reaching in and
  // closing the overlay out from under an open panel — the swap re-seeds
  // overlayState wholesale, and this must survive it untouched.
  //
  // SNOW-857: the stored value is now read RAW rather than through
  // ``readBoolStorage``, because "the user has never touched this switch"
  // and "the user switched it off" have to stay distinguishable. They were
  // the same value — ``false`` — for this overlay's whole life, and that is
  // exactly what an auto-on rule cannot work against: it would either
  // override a deliberate off, or never fire for anyone.
  //
  // Same technique, and for the same reason, as SNOW-656's bulletins/l4
  // hand-over a few lines below — see its comment.
  //
  //   'true' / 'false' — the user said so, and their choice always wins.
  //   null             — untouched, so the effective state is derived.
  //
  // The DERIVED state is "on while offline", which is the whole of
  // SNOW-857. Offline is when the reader has no other cue for where their
  // detailed coverage ends — SNOW-856's shared base layer means the map
  // now draws coarsely everywhere rather than going blank at the edge of a
  // download — and it is the only time the answer is worth the ink. Online
  // it is noise over a map that can fetch anything.
  let downloadedOverlayPreference = readStorage(OVERLAY_STORAGE_KEY.downloads);

  /**
   * Whether the overlay should be painted right now.
   *
   * @returns {boolean}
   */
  const downloadedOverlayShouldPaint = () => {
    if (downloadedOverlayPreference === 'true') return true;
    if (downloadedOverlayPreference === 'false') return false;
    // Untouched: follow the connection. `pwaConnectivity` is the EFFECTIVE
    // state (interface up AND no latched or user-forced offline mode), not
    // `navigator.onLine` — a user who has forced offline mode is exactly
    // the reader this overlay is for. The bare `navigator.onLine` fallback
    // matches every other consumer's, for a page where pwa_offline.js has
    // not run.
    const online = window.pwaConnectivity
      ? window.pwaConnectivity.isOnline()
      : navigator.onLine !== false;
    return !online;
  };

  let downloadedOverlayVisible = downloadedOverlayShouldPaint();

  // The bulletin-boundary layer (internal key ``l3``) is not an overlay the
  // user toggles — it is a companion to the choropleth, drawn whenever the
  // choropleth is. It keeps its own key for the lazy-load machinery (its data
  // is per-date and fetched separately from the region geometry), but its
  // visibility is governed by another key's state rather than its own. This
  // maps an overlay key to the key that governs it; a key absent here governs
  // itself.
  //
  // Rationale: the boundary answers "which of these regions share one
  // bulletin?", which is only a meaningful question while that day's bulletin
  // data is on screen. Shown alone it is a set of outlines around nothing;
  // hidden while the choropleth is on, the fill implies each micro-region was
  // judged independently when most were not.
  //
  // SNOW-656: the governor moved from ``l4`` to ``bulletins``. The boundary is
  // a BULLETIN concept — the dissolved outer boundary of every micro-region
  // sharing one bulletin — and, like the choropleth and unlike the
  // micro-region geography, it is date-bound. It rode on ``l4``'s key only
  // because that key used to mean both things.
  const OVERLAY_VISIBILITY_GOVERNOR = { l3: 'bulletins' };
  const governorFor = (key) => OVERLAY_VISIBILITY_GOVERNOR[key] || key;

  // SNOW-872: the opening view, as the server configured it — see
  // mapDefaults() in map_state.js. Every read below is a DEFAULT: it applies
  // only where the device has nothing stored, so a returning visitor's own
  // choices always win over a changed setting.
  const MAP_DEFAULTS = mapDefaults();

  // SNOW-473: this seed is re-run inside the ``styledata`` handler after a
  // basemap swap (search "SNOW-473") — keep the two blocks in sync when adding
  // an overlay key.
  for (const key of ['weather', 'terrain_filter', 'unsupported']) {
    overlayState[key] = readBoolStorage(OVERLAY_STORAGE_KEY[key], false);
  }
  // SNOW-1731: every line on by default; a stored "off" stays off.
  overlayState.routes = readBoolStorage(OVERLAY_STORAGE_KEY.routes, true);
  // SNOW-1742: Your season, ticked unless switched off; signed in only
  // (the trip lines feed is the reader's own).
  overlayState.your_season =
    !!TRIP_LINES_URL && readBoolStorage(OVERLAY_STORAGE_KEY.your_season, true);
  // SNOW-1377: on unless switched off. A page without the terrain tiles has
  // no layer to draw, so it is off there.
  overlayState.problem_terrain =
    PROBLEM_TERRAIN_ENABLED && readBoolStorage(OVERLAY_STORAGE_KEY.problem_terrain, true);
  // SNOW-1290: on unless switched off.
  overlayState.community_reports = readBoolStorage(OVERLAY_STORAGE_KEY.community_reports, true);
  // SNOW-1285: the two ski-touring parts, on unless switched off.
  overlayState.ski_tours = SKI_ROUTES_ELIGIBLE && readBoolStorage(OVERLAY_STORAGE_KEY.ski_tours, true);
  overlayState.ski_summits = SKI_ROUTES_ELIGIBLE && readBoolStorage(OVERLAY_STORAGE_KEY.ski_summits, true);
  // SNOW-1384: the wildlife rest zones, off unless switched on.
  overlayState.rest_zones = SKI_ROUTES_ELIGIBLE && readBoolStorage(OVERLAY_STORAGE_KEY.rest_zones, false);
  // 2026-10-23: "By bulletin" left the terrain filter for a row of its own,
  // now "Sync with map terrain". A device that left the filter switched on
  // in that colour comes back with problem terrain on and the filter off,
  // and the stored filter's mode becomes 'match' so this runs once. Before
  // the menu rows are seeded below, so they open on the carried-over state.
  if (TERRAIN_FILTER_ELIGIBLE) {
    let storedFilter = null;
    try {
      storedFilter = JSON.parse(readStorage(TERRAIN_FILTER_STORAGE_KEY) || 'null');
    } catch (_err) {
      storedFilter = null;
    }
    if (storedFilter && storedFilter.mode === 'bulletin') {
      // A page without the layer has nothing to carry over to, so the
      // filter stays on in its default colour instead.
      if (overlayState.terrain_filter && PROBLEM_TERRAIN_ENABLED) {
        overlayState.terrain_filter = false;
        overlayState.problem_terrain = true;
        writeStorage(OVERLAY_STORAGE_KEY.terrain_filter, 'false');
        writeStorage(OVERLAY_STORAGE_KEY.problem_terrain, 'true');
      }
      writeStorage(TERRAIN_FILTER_STORAGE_KEY, JSON.stringify({ ...storedFilter, mode: 'match' }));
    }
  }
  // The three EAWS boundary tiers. At most one is configured on, so each asks
  // the same question of the same value rather than carrying a literal.
  for (const key of ['l1', 'l2', 'l4']) {
    overlayState[key] = readBoolStorage(
      OVERLAY_STORAGE_KEY[key], MAP_DEFAULTS.boundary === key,
    );
  }
  // SNOW-656: seeded from the legacy ``l4`` key until ``bulletins`` has been
  // written once, so a device carrying ``l4=false`` comes back with BOTH rows
  // off. Raw reads, not readBoolStorage, because "absent" and "explicitly
  // false" have to stay distinguishable for that hand-over to work.
  overlayState.bulletins = BULLETINS_CORE.seedFromLegacy(
    readStorage(OVERLAY_STORAGE_KEY.bulletins),
    readStorage(OVERLAY_STORAGE_KEY.l4),
    // undefined when the page carries no configured step, which
    // seedFromLegacy reads as "use DEFAULT_STEP".
    MAP_DEFAULTS.opacityStep,
  );
  bulletinsVisibility = createBulletinsVisibility(overlayState.bulletins);
  /**
   * The favourites overlay's boot preference, gated on eligibility.
   *
   * Favourites is the one overlay that defaults ON, so an ineligible visitor
   * would otherwise start with it "enabled" over a layer that can never load:
   * the lazy-load path returns early without a ``FAVOURITES_URL`` and nothing
   * is drawn. That was invisible while the only control was a switch inside
   * the favourites panel, which already said "sign in" beside it — but
   * SNOW-904 put the row in the layers menu next to a header that counts the
   * layers reported on, and a count of one over an empty map is a false
   * statement about the map.
   *
   * The gate is on the READ rather than on the render, so ``isEnabled()`` is
   * honest for the roundel overlay state too. Nothing here writes storage, so a real
   * preference survives signing out and back in.
   *
   * @returns {boolean} True when the overlay may start visible.
   */
  const readFavouritesPreference = () =>
    FAVOURITES_ELIGIBLE &&
    readBoolStorage(OVERLAY_STORAGE_KEY.favourites, true);

  overlayState.favourites = readFavouritesPreference();

  // SNOW-172: Country toggle state — which country's geometry is shown.
  // Each key maps to a boolean (visible/hidden), persisted in localStorage
  // under snowdesk.map.overlay.country.<code>.
  //
  // SNOW-872: which codes start on is configured rather than literal. The
  // menu row — and so the setting behind it — names a PROVIDER, and
  // overlayKeyForCountry resolves each code back to the row that owns it, so
  // ALBINA switching both AT and IT stays COUNTRY_GROUPS's business alone.
  const COUNTRY_KEYS = ['ch', 'fr', 'at', 'it'];
  const COUNTRY_STORAGE_KEY = (code) => `snowdesk.map.overlay.country.${code}`;
  const countryState = {};
  for (const code of COUNTRY_KEYS) {
    countryState[code] = readBoolStorage(
      COUNTRY_STORAGE_KEY(code),
      MAP_DEFAULTS.overlays.has(overlayKeyForCountry(code)),
    );
  }
  // SNOW-236: Mirror the initial state into the module-scope COUNTRY_STATE
  // so the scrubber IIFE can read it for country-aware effective-last computation.
  Object.assign(COUNTRY_STATE, countryState);
  // loadedCountries tracks which countries' GeoJSON has been fetched already
  // so we don't re-fetch on each toggle-on.
  const loadedCountries = new Set();
  // SNOW-891: each country's season ratings, kept once fetched, and which of
  // them have been merged into the shared season cache. Separate from
  // ``loadedCountries`` because the two are no longer the same question:
  // boot loads the GEOMETRY of every country the basemap outlines, whether
  // or not a provider row claims it, so a country can be loaded with its
  // ratings still unfetched — and a provider row can be switched off and on
  // repeatedly, each time needing the paint but not the payload.
  const COUNTRY_RATINGS = new Map();
  const mergedRatings = new Set();

  // Reflect the persisted overlay state on first paint so the popover
  // matches reality before the click handler at the bottom of the file
  // takes over.
  if (basemapMenu) {
    for (const btn of basemapMenu.querySelectorAll(
      '.basemap-menu-item--overlay',
    )) {
      const key = btn.dataset.overlayKey;
      // SNOW-172: country toggle buttons use countryState, not overlayState.
      let checked;
      if (key && key.startsWith('country.')) {
        // SNOW-658: a provider row can own more than one country (ALBINA:
        // AT + IT), so it is checked only when EVERY code it switches is on.
        // Checked-when-any would claim coverage the map is not drawing.
        checked = countryCodesFor(key).every((code) => countryState[code]);
      } else if (key === 'downloads') {
        // SNOW-904: the downloaded-areas row, back in this menu after
        // SNOW-645 moved it into the "Manage downloads" sheet. It is the one
        // row whose state is NOT a key of overlayState — it is a TRI-state
        // (SNOW-857), read raw a few hundred lines above precisely so that
        // null ("untouched", which derives to "on while offline") stays
        // distinguishable from an explicit 'false'.
        //
        // So it seeds from the DERIVED answer, and nothing on this path
        // writes localStorage. A seeding pass that persisted what it read
        // would convert every untouched device into "explicitly off" on its
        // next page load and kill the auto-on for good; the picker writes
        // through the bridge, on a real click, and only then.
        checked = downloadedOverlayVisible;
      } else if (key === 'terrain') {
        // SNOW-1109: the terrain filter's row. Its state is overlayState's
        // ``terrain_filter`` (the storage key's name), not a key of its own.
        checked = overlayState.terrain_filter;
      } else if (key === 'problem_terrain') {
        // SNOW-1377: the row says what is drawn — the bulletinTerrainShown()
        // rule, which is declared further down. Off the map_modes flag
        // Steep terrain's colours replace the bulletin's slopes while it is
        // drawn; behind it (SNOW-1586) the two draw together.
        checked = overlayDrawn('problem_terrain')
          && (MAP_MODES_ENABLED || !overlayDrawn('terrain_filter'));
      } else {
        checked = overlayState[key];
      }
      btn.setAttribute('aria-checked', checked ? 'true' : 'false');
      // SNOW-656: the Bulletins control is five radio segments carrying a
      // numeric step, not a checkbox — it has no data-overlay-key and so
      // never reaches this loop. applyBulletinsVisibility seeds it instead,
      // from the same overlayState.bulletins this reads for everything else.
    }
  }

  const RESORTS_BY_REGION  = {};

  // The EAWS danger-scale palette, which the standard mandates and this
  // project does not adjust. Literal values because MapLibre paint
  // properties cannot read a CSS variable — the same five colours live in
  // src/css/main.css @theme for every other surface. Keep the two in step.
  //
  // very_high is #820100, from SLF's interpretation guide: EAWS gives level
  // 5 no colour of its own, SLF darkens it (Hugo, SNOW-739). It was
  // #a500a5 — a magenta belonging to no scale — from this layer's first
  // commit, so the map alone painted a level-5 region a colour the legend,
  // the tiles and the calendar never used.
  const RATING_COLOURS = {
    low:          '#ccff66',
    moderate:     '#ffff00',
    considerable: '#ff9900',
    high:         '#ff0000',
    very_high:    '#820100',
    no_rating:    '#e0e0e0',
  };

  // Basemap style JSON URL is resolved above from settings.BASEMAP_STYLES
  // × localStorage × the env-resolved default. The picker (SNOW-58) lets
  // the user pick at runtime via MAP.setStyle(); the style.load handler
  // registered inside the boot handler (onFirstStyleLoad) re-installs our source + layers
  // when the new style finishes loading.
  //
  // Initial view is framed via `bounds` around Switzerland rather than a
  // hand-tuned center/zoom pair — `bounds` adapts to viewport aspect
  // ratio automatically, which matters now that SNOW-35 made the map
  // full-bleed (previously the frame was a fixed 390px phone mock).
  //
  // SNOW-737: the frame and the three camera limits are named here rather
  // than written inline in the constructor, because the stored-viewport
  // validation below needs the same numbers. Two copies of `maxZoom` would
  // be a restore that accepts a camera the map then clamps — the silent
  // failure map_viewport_core.js exists to avoid.
  const DEFAULT_BOUNDS = [[5.9, 45.8], [10.5, 47.9]];
  const MIN_ZOOM = 4;
  // SNOW-442: raised from 12. The swisstopo base vector source
  // (ch.swisstopo.base.vt) publishes a TileJSON `maxzoom` of 14 and its
  // style authors layers up to zoom 20; MapLibre overzooms vector tiles
  // cleanly above 14, so 18 was chosen to allow close-in reading without
  // exposing genuinely blank overzoomed tiles at the extreme end.
  const MAX_ZOOM = 18;
  // (Bounds taken from console.log when ?debug=true)
  // West / south / north match the original Western-European frame
  // (Atlantic buffer / French Alps min lat / Stuttgart-ish top). East
  // extended from 17° to 23° to cover the full Austrian / Slovenian /
  // northern-Balkan arc visible in the avalanche-region polygons.
  const MAX_BOUNDS = [[0.9482, 41.9952], [19.6674, 49.9983]];

  // Canonical SLF region-ID shape (e.g. "CH-4115", "AT-02-14",
  // "IT-32-BZ-15-02"). Anything else is rejected before it reaches any href
  // to prevent a malformed GeoJSON payload turning into an open-redirect /
  // javascript: URL on the client.
  //
  // SNOW-737 hoisted this out of the ``load`` handler to here: the deep-link
  // check below runs before the map is constructed and needs the same
  // definition of "a valid region id" the hash resolution, the GeoJSON-id
  // check and the CTA href validation already share. A fourth call site with
  // its own looser idea of the shape is exactly what that sharing exists to
  // prevent.
  const REGION_ID_RE = /^[A-Za-z]{2}(-[A-Za-z0-9]+)+$/;

  // SNOW-737: restore the camera the visitor last left, unless the URL
  // already names somewhere specific.
  //
  // Both deep links are excluded, for the same reason: each moves the
  // camera to its target inside the `load` handler — `?favourite=` flies
  // to its pin (see openFavouriteDeepLink), and since SNOW-1625 a
  // `#REGION-ID` hash frames its region (openRegion), once its country
  // has loaded — so a restore would only make the visitor watch a
  // pointless jump from their old viewport to the target. Before SNOW-1625
  // a hash selected its region without framing it, and the default frame
  // was the point of this exclusion; it is still where a held region's
  // map waits for its country.
  //
  // Matched against REGION_ID_RE rather than tested for a non-empty hash: a
  // stray '#' left in the URL by some other surface is not a deep link, and
  // treating it as one would silently cost the visitor their restore.
  const hasDeepLink = (
    REGION_ID_RE.test(location.hash.slice(1))
    || new URLSearchParams(location.search).has('favourite')
  );
  const storedViewport = hasDeepLink ? null : self.pwaViewportCore.restore(
    readStorage(VIEWPORT_STORAGE_KEY),
    { minZoom: MIN_ZOOM, maxZoom: MAX_ZOOM, maxBounds: MAX_BOUNDS },
  );
  // SNOW-1450: a link's own camera (`?at=lng,lat,zoom,pitch,bearing`, as
  // the retired /map/3d/ and its route links wrote it) beats the stored
  // one, for every reader; map_view_core.readCamera drops a malformed one.
  // It is read once and leaves the address bar below, as ?route_share=
  // does, so a reload or a copied link opens where the reader has since
  // moved to rather than back where the link began.
  const linkedViewport = MAP_VIEW_CORE ? MAP_VIEW_CORE.readCamera(location.search) : null;
  const bootSource = linkedViewport || storedViewport;
  // A linked tilt is kept when the map boots into 3-D; map_view_3d.js reads
  // it from snowdeskMapState.linkedPitch, since `at` is gone by then. A
  // pitch of 0 (a route link's own framing among them) is not a tilt asked
  // for, and gets the opening one.
  LINKED_PITCH = linkedViewport && linkedViewport.pitch > 0 ? linkedViewport.pitch : null;
  // SNOW-1449: the coverage half of the boot view. A ?view=3d whose camera
  // opens outside the elevation's coverage (terrain_filter_core's
  // SWISS_BOUNDS, the one copy of it; SNOW-1459 widened the class tiles'
  // COVERAGE_BOUNDS, not 3D) boots flat, and a flagged
  // reader's address bar loses the parameter, so a copied link says what
  // they see.
  // SNOW-1460: with the map past the border (`#map` carries its OSM style
  // URL, for every reader since SNOW-1615), 3-D opens over the Alps, a ring
  // that arrives after this script (map_beyond_switzerland.js hands it to
  // map_view_3d.js), so the boot is left to the 3-D view, which lays a
  // camera outside it flat on the reader's basemap.
  const bootCoverageDeferred = !!mapEl && !!mapEl.dataset.osmStyleUrl;
  if (bootView === '3d' && !bootCoverageDeferred) {
    const centre = bootSource
      ? { lng: bootSource.center[0], lat: bootSource.center[1] }
      : { lng: (DEFAULT_BOUNDS[0][0] + DEFAULT_BOUNDS[1][0]) / 2, lat: (DEFAULT_BOUNDS[0][1] + DEFAULT_BOUNDS[1][1]) / 2 };
    const coverage = self.pwaTerrainFilterCore ? self.pwaTerrainFilterCore.SWISS_BOUNDS : null;
    if (!MAP_VIEW_CORE.covers(centre, coverage)) bootView = 'flat';
  }
  const bootParams = new URLSearchParams(location.search);
  const linkCarriesCamera = !!MAP_VIEW_CORE && bootParams.has(MAP_VIEW_CORE.CAMERA_PARAM);
  if (MAP_VIEW_ENABLED || linkCarriesCamera) {
    if (linkCarriesCamera) bootParams.delete(MAP_VIEW_CORE.CAMERA_PARAM);
    const stripped = bootParams.toString();
    let bootSearch = stripped ? '?' + stripped : '';
    if (MAP_VIEW_ENABLED) bootSearch = MAP_VIEW_CORE.withView(bootSearch, bootView);
    if (bootSearch !== location.search) {
      history.replaceState(history.state, '', location.pathname + bootSearch + location.hash);
    }
  }
  // The basemap the map boots on: swisstopo winter in 3-D, the reader's own
  // flat (map_view_core.basemapFor; the preference is read, not written).
  const initialBasemapKey = layerExplainerRequested
    ? 'swisstopo_winter'
    : (MAP_VIEW_CORE ? MAP_VIEW_CORE.basemapFor(bootView, preferredBasemapKey) : preferredBasemapKey);
  const initialBasemapUrl = BASEMAP_OPTIONS[initialBasemapKey];
  // `bounds` and `center`/`zoom` are alternatives, not a pair, so exactly one
  // of the two shapes is spread into the constructor below. SNOW-1449: a
  // flat boot zeroes a stored pitch (map_view_core.bootCamera), so a tilt
  // is never remembered on the device; the bearing is kept. SNOW-1450: a
  // linked camera's pitch too, outside the 3D view.
  const bootViewport = MAP_VIEW_CORE ? MAP_VIEW_CORE.bootCamera(bootSource, bootView) : storedViewport;
  const initialCamera = bootViewport || {
    bounds: DEFAULT_BOUNDS,
    fitBoundsOptions: { padding: 20 },
  };

  // SNOW-893: the constructor is the one call in this file that can take the
  // whole page down. MapLibre throws from it when the browser will not give
  // it a WebGL context — an old Android device, a GPU blocklist, a hardened
  // privacy configuration — and `maplibregl` being undefined (its script
  // failed to load) throws here too.
  //
  // Everything in this file is inside ONE IIFE, so an uncaught throw here
  // skips every statement below it. That includes `map.on('error', …)` and
  // the offline fallback style it installs, both of which are defined
  // further down: the handlers for "the map is in trouble" sit underneath
  // the thing that fails, and so never exist. The other scripts on the page
  // are separate files and still run, which is why the failure used to
  // render the full map furniture — roundels, scrubber, legend, search —
  // around an empty grey box with nothing saying what had happened.
  //
  // `let`, not `const`: it has to be assignable from inside the try. Every
  // read below is after the early return, so it is never null there.
  let map = null;
  try {
    map = new maplibregl.Map({
      container: 'map',
      ...initialCamera,
      // ESRI basemaps (see resolveBasemapStyle) can't be handed to the
      // constructor synchronously — boot them with an empty style and swap
      // the fetched+rewritten style in once it resolves (below). Native
      // basemaps load directly from their URL.
      style: ESRI_BASEMAP_KEYS.has(initialBasemapKey)
        ? { version: 8, sources: {}, layers: [] }
        : initialBasemapUrl,
      minZoom: MIN_ZOOM,
      maxZoom: MAX_ZOOM,
      maxBounds: MAX_BOUNDS,
      // SNOW-1449: the flat map does not tilt. Only 3-D does, and
      // map_view_3d.js opens the ceiling (map_3d_core.MAX_PITCH) when it
      // enters, or while a tilt gesture in Terrain may enter it; 85 is
      // MapLibre's own ceiling, for the moment before it has run.
      maxPitch: bootView === '3d' ? 85 : 0,
      // SNOW-230: attribution moved to top-right so the scrubber can sit
      // flush at the bottom edge. Disable the default bottom-right slot and
      // add it explicitly at the desired corner after the Map is constructed.
      attributionControl: false,
    });
  } catch (err) {
    // Reveal the server-rendered unavailable panel and stamp #map so the
    // stylesheet hides every other child of it. Both live in
    // _map_embed.html / map.css: no copy and no class string is built here,
    // which keeps the words in the message catalogue and the classes under
    // ds-lint.
    const unavailable = document.getElementById('map-unavailable');
    if (unavailable) unavailable.hidden = false;
    mapEl.dataset.mapUnavailable = 'true';
    // Nothing else on the page can recover from this, so say so once, loudly
    // enough to show up in a support session. There is no global error
    // reporter yet — SNOW-894 adds one, and this is exactly the failure it
    // exists to make visible.
    console.error('[map] MapLibre could not start — the map is unavailable', err);
    return;
  }
  // Expose for sibling IIFEs (timelapse, season scrubber). FEATURE_BY_ID
  // and FEATURE_BY_REGION_ID are at module scope and get populated below.
  MAP = map;

  // SNOW-483: degrade gracefully when the basemap style JSON can't be
  // fetched — offline, the SW treats the third-party style URL as
  // network-only, so the fetch fails, MapLibre never fires ``style.load``, and
  // every overlay installed inside the boot handler (``onFirstStyleLoad``) below is skipped,
  // leaving a blank canvas even though the regions GeoJSON and ratings are
  // both SW-cached and fetch fine offline. MapLibre emits ``error`` for many
  // benign reasons too (tile/glyph 404s, SNOW-478), so the gate is
  // ``!map.isStyleLoaded()``: no style is currently up, so the error means
  // "there is no usable style right now" rather than "a loaded style had a
  // benign hiccup". That window is (rarely) also open during a user-driven
  // basemap swap via the picker (basemapPickerInit, further down this
  // file) — if that swap's style genuinely 404s, this engages the fallback
  // rather than leaving the previous basemap in place. Accepted as unlikely
  // (CDN-hosted basemap styles/sprites don't 404 in practice) rather than
  // worth a structural exclusion.
  //
  // Two distinct situations share this handler:
  //  - cold boot: the initial style URL fails before anything has loaded.
  //  - failed recovery: the ``online`` listener below retries the real
  //    basemap via ``map.setStyle(url)``. ``resolveBasemapStyle`` resolves
  //    immediately for a native (non-ESRI) basemap — it never rejects, it
  //    just hands the URL straight to ``setStyle`` — so if that URL then
  //    fails to load (still offline) with no style currently active, this
  //    reinstates the fallback rather than leaving the map with nothing to
  //    render until the *next* ``online`` event.
  // Re-engaging is idempotent and loop-safe: ``buildFallbackStyle`` returns
  // a synchronous inline style with no external fetch, so it becomes
  // "loaded" immediately and every subsequent benign error returns at the
  // ``isStyleLoaded()`` guard above.
  //
  // SNOW-492: the ``!isStyleLoaded()`` guard alone is too broad — it's
  // transiently ``false`` mid-zoom while tiles are in flight, and an
  // offline zoom to an uncached tile resolves as an HTTP 504 from the SW's
  // ``_basemapStaleWhileRevalidate`` (sw.js), which MapLibre reports as a
  // benign, source-scoped ``error`` (it overzooms/retries on its own). That
  // was wrongly swapping in the empty fallback style permanently. MapLibre
  // 4.7.1 merges the firing source's evented-parent data — ``sourceId`` — up
  // through Style to Map for every tile/source error (see
  // ``Style.addSource``'s ``setEventedParent(style, {..., sourceId})``);
  // tile-load failures also carry ``tile`` directly. A genuine
  // style-document load failure (``Style.loadURL``'s catch, the cold-boot
  // and failed-recovery cases this fallback exists for) fires on the Style
  // object itself, whose evented-parent data is only ``{style}`` — never
  // ``sourceId``/``tile``. So checking for either first, before the
  // ``isStyleLoaded()`` guard, filters out the benign case without
  // masking a real style failure.
  //
  // SNOW-1531: the handler itself now lives in map_sprite_notice.js, which
  // runs the two checks above unchanged and adds a third between them: a
  // sprite file that won't load keeps the map (its icons go missing and a
  // toast says so) rather than swapping in the fallback.
  window.pwaMapSpriteNotice.attach(map, {
    installFallback: () => {
      basemapFallbackActive = true;
      map.setStyle(buildFallbackStyle());
    },
  });

  // SNOW-483: only a real style load clears the fallback flag — a native
  // ``setStyle(url)`` retry that still fails offline won't reject its
  // internal fetch, so ``styledata`` (which fires for every style change,
  // including a failed one that never becomes "loaded") plus the sentinel
  // ``name`` check is what tells a real basemap apart from a retry that's
  // still degraded. Coexists with the SNOW-473 ``styledata`` listener
  // registered inside the boot handler (``onFirstStyleLoad``) below — multiple listeners are fine.
  map.on('styledata', () => {
    if (!basemapFallbackActive) return;
    if (!map.isStyleLoaded()) return;
    if (map.getStyle()?.name === 'snowdesk-offline-fallback') return;
    basemapFallbackActive = false;
  });

  // SNOW-843: teach the service worker which origins THIS style fetches
  // from, so its tiles can be opportunistically cached (see
  // `learnBasemapTileOrigins` above for why the style catalogue alone is
  // not enough).
  //
  // SNOW-870: the timing rule, which was never written down and which
  // SNOW-843's `style.load` + one-shot `idle` pair got wrong. A source
  // declared by `url` — a TileJSON document, which is how swisstopo names
  // both of its vector sources — has an EMPTY `tiles` at `style.load`,
  // because that document has not been fetched yet. So `style.load` alone
  // structurally cannot learn a swisstopo tile host. And `idle` is a
  // guarantee of nothing: it needs a completed render pass, so it may
  // never fire at all (it did not, in the reported trace), and on a
  // device that does render it can arrive BEFORE the TileJSON resolves.
  // Either way the five `vectortiles0-4.geo.admin.ch` hosts never joined
  // the allowlist and every swisstopo tile classified `unclassified` for
  // the whole session.
  //
  // `style.load` stays: it is cheap, and it catches a source whose `tiles`
  // are declared inline plus `style.sprite` / `style.glyphs`, which are
  // plain strings on the parsed style and already resolved by then.
  //
  // `sourcedata` with `sourceDataType === 'metadata'` is what MapLibre
  // emits when a source's TileJSON has resolved, which is the first moment
  // its tile URLs are knowable. The guard is load-bearing: the `content`
  // variant of the same event fires per TILE — hundreds of times during a
  // pan — and each unguarded call would run `getStyle()`, the exact cost
  // SNOW-614 removed from the attribution handler below.
  //
  // Bound once here rather than inside `style.load`, and never unbound:
  // one listener covers every future basemap swap with no accumulation
  // and no bookkeeping. The `once`-then-`off` pattern used for favourites,
  // resorts and routes is deliberately not copied — those wait for one
  // named source to appear, this has to keep working across every style.
  // Repeat calls are free: nothing is re-sent for a set that has not grown.
  map.on('style.load', () => learnBasemapTileOrigins(map));
  map.on('sourcedata', (e) => {
    if (e && e.sourceDataType === 'metadata') learnBasemapTileOrigins(map);
  });

  // SNOW-483: retry the real basemap once connectivity returns. Reuses the
  // ESRI-aware resolver (resolveBasemapStyle) so a reconnect while an ESRI
  // basemap is selected re-fetches and rewrites it exactly as boot does; the
  // ``.catch`` swallows a still-failing fetch so we stay degraded and simply
  // retry on the next ``online`` event.
  //
  // SNOW-1449: the basemap retried is the one the map should be drawing
  // NOW: swisstopo winter in 3-D (map_view_3d.js publishes the live view),
  // else the reader's current choice, which the picker may have changed
  // since boot. Retrying the boot basemap would swap swisstopo winter out
  // from under 3-D, or bring back a choice the reader had left.
  /**
   * The view the map is drawn in now: map_view_3d.js publishes it once it
   * has booted, and until then it is the boot view.
   *
   * @returns {string} ``flat`` or ``3d``.
   */
  const liveView = () => (window.pwaMapView ? window.pwaMapView.get() : bootView);

  const liveBasemapKey = () => {
    if (layerExplainerRequested) return initialBasemapKey;
    const stored = readStorage(BASEMAP_STORAGE_KEY);
    const preferred = stored && BASEMAP_OPTIONS[stored] ? stored : DEFAULT_BASEMAP_KEY;
    return MAP_VIEW_CORE ? MAP_VIEW_CORE.basemapFor(liveView(), preferred) : preferred;
  };
  window.addEventListener('online', () => {
    if (!basemapFallbackActive) return;
    const key = liveBasemapKey();
    resolveBasemapStyle(key, BASEMAP_OPTIONS[key])
      .then((style) => map.setStyle(style))
      .catch(() => {});
  });

  // SNOW-445: the on-map zoom pill was a debug artefact and has been removed.
  // Expose the live camera on the console instead — window.snowdeskMap is the
  // MapLibre instance, with a convenience read-only `zoom_level` getter so a
  // developer can just read `snowdeskMap.zoom_level` (equivalent to
  // `snowdeskMap.getZoom()`). SNOW-1460: map_beyond_switzerland.js, loaded
  // after the bundle for readers in its flag, reads the instance from here.
  Object.defineProperty(map, 'zoom_level', {
    get() {
      return map.getZoom();
    },
  });
  window.snowdeskMap = map;

  // Swap in the resolved ESRI style once fetched (no-op for native
  // basemaps, which already loaded from their URL in the constructor).
  if (ESRI_BASEMAP_KEYS.has(initialBasemapKey)) {
    resolveBasemapStyle(initialBasemapKey, initialBasemapUrl)
      .then((style) => map.setStyle(style));
  }

  // SNOW-230: render tile attribution inside the unified map-info panel
  // rather than as a separate MapLibre corner control. We walk the active
  // style's sources and join their unique attribution strings, refreshing
  // on every basemap swap so the panel always reflects the current tile
  // provider. MapLibre's own attribution control is disabled via
  // ``attributionControl: false`` on the Map constructor above.
  const attributionTarget = document.getElementById('map-attribution-text');
  // SNOW-640: the whole section, so an empty union collapses the heading
  // along with the text instead of leaving "Map data" over a blank line.
  const attributionSection = document.getElementById('map-attribution-section');
  // SNOW-1597: the same credits in the map's corner while full map is on,
  // which hides the (i) card above with every other control. CSS shows it
  // only under html[data-full-map]; it is written whatever the state, so a
  // press on the toggle never waits for the next basemap swap.
  const fullMapCredits = document.getElementById('map-full-credits');

  // SNOW-614: the source-id list for the current style, and the last string
  // written to the panel.
  //
  // ``sourcedata`` fires for every tile of every source — hundreds of times
  // during a pan — and this handler ran ``getStyle()`` (which serialises
  // the whole style object) and then an ``innerHTML`` write on each one,
  // for a string that only ever changes on a basemap swap. The ids come
  // from the style, so they are re-read on ``style.load`` and cached
  // between; the string is compared before the write, so the parse-and-
  // reflow only happens when the text actually differs.
  /** @type {string[]|null} */
  let attributionSourceIds = null;
  let attributionHtml = null;

  const updateMapAttribution = () => {
    if (!attributionTarget) return;
    if (!attributionSourceIds) {
      const style = map.getStyle && map.getStyle();
      if (!style || !style.sources) return;
      attributionSourceIds = Object.keys(style.sources);
    }
    const seen = new Set();
    // ``getStyle().sources`` returns the static style config, which does
    // not include the attribution string for tilejson-backed sources —
    // that arrives on the runtime ``Source`` instance after the tilejson
    // resolves. ``map.getSource(id)`` is the public path to that
    // instance, mirroring what MapLibre's own AttributionControl uses.
    // That is also why the ids can be cached but the lookup cannot: the
    // set of ids is fixed by the style, the strings on them are not.
    for (const id of attributionSourceIds) {
      const src = map.getSource(id);
      if (src && src.attribution) seen.add(src.attribution);
    }
    // SNOW-1605: part by part, so a provider two sources both credit
    // (Mapterhorn, from the 3D elevation and the slope classes) shows once.
    const legendCore = self.pwaMapLegendCore;
    const html = legendCore
      ? legendCore.joinCredits(Array.from(seen))
      : Array.from(seen).join(' &middot; ');
    if (html === attributionHtml) return;
    attributionHtml = html;
    // Source attribution strings carry trusted HTML (provider links) — we
    // assign innerHTML rather than textContent so the same anchors that
    // MapLibre's stock AttributionControl renders stay clickable. The
    // basemap URLs are server-controlled, so the trust boundary matches.
    attributionTarget.innerHTML = html;
    if (fullMapCredits) fullMapCredits.innerHTML = html;

    // SNOW-640: no source carried an attribution, so there is nothing to
    // put under the heading. Collapse the section rather than paint an
    // empty box — which is what staging showed, because the self-hosted
    // style rewrite drops the TileJSON `url` and every field that only
    // lived there, attribution included (the same line SNOW-604 caught
    // taking minzoom/maxzoom with it).
    //
    // Collapsing is the honest presentation of "we have nothing", NOT the
    // fix: OpenFreeMap serves OSM under ODbL, which requires attribution,
    // so an empty union on the default basemap is a licence problem to be
    // fixed where the style is served (`rewrite_style.py` in the
    // snowdesk-tiles repo, with a matching check in its `verify.sh`). The
    // warning is here so collapsing the section cannot quietly hide that
    // from whoever is looking at the page — a missing panel is easier to
    // overlook than an empty one, which is exactly the risk this branch
    // introduces.
    //
    // No fallback string is invented here on purpose: the correct credit
    // depends on which basemap is active (five are offered, three of them
    // national services), and a wrong attribution is worse than none.
    if (attributionSection) attributionSection.hidden = !html;
    if (!html) {
      console.warn(
        '[map] SNOW-640: no source in the active style carries an ' +
          'attribution — the "Map data" section is hidden. If this is the ' +
          'default basemap, the served style is missing an ODbL-required ' +
          'credit and needs fixing at the origin.',
      );
    }
  };
  // SNOW-1460: a source added after `style.load` (the OpenStreetMap and
  // relief sources map_beyond_switzerland.js splices in) is not in the
  // cached ids, so its credit would never show. A `sourcedata` for an id
  // the cache does not hold clears it; the check is a lookup in a short
  // list, so the per-tile events stay cheap.
  map.on('sourcedata', (e) => {
    if (attributionSourceIds && e && e.sourceId && !attributionSourceIds.includes(e.sourceId)) {
      attributionSourceIds = null;
    }
    updateMapAttribution();
  });
  map.on('style.load', () => {
    // A new style means a new source set and, usually, a new provider —
    // both caches have to go, or the panel would keep naming the basemap
    // the user just switched away from.
    attributionSourceIds = null;
    attributionHtml = null;
    updateMapAttribution();
  });

  // SNOW-68: log zoom level on each zoom gesture when debug mode is active.
  // Also logs visible bounds on every move (zoom or pan) so the current
  // viewport can be lifted straight into a `maxBounds` config.
  const logViewport = (label) => {
    if (!DEBUG) return;
    const b = map.getBounds();
    const fmt = (n) => n.toFixed(4);
    console.log(
      `[map] ${label} zoom:`, map.getZoom().toFixed(2),
      'bounds:', `[[${fmt(b.getWest())}, ${fmt(b.getSouth())}], [${fmt(b.getEast())}, ${fmt(b.getNorth())}]]`,
    );
  };
  map.on('zoomend', () => logViewport('zoomend'));
  map.on('moveend', () => logViewport('moveend'));

  // ---- Remember where the visitor left the camera (SNOW-737) ----
  //
  // Bound HERE, immediately after the constructor, rather than inside the
  // ``load`` handler. ``load`` does not fire when the basemap style fails to
  // load, which is a real state this map reaches — it is the whole reason
  // SNOW-483's inline fallback style exists — and a viewport that quietly
  // stops being remembered whenever the visitor is offline is worse than one
  // that is never remembered at all, because it looks like it works.
  //
  // Binding this early is safe: the constructor's ``bounds`` framing sets the
  // camera WITHOUT emitting ``moveend`` (verified against MapLibre 4.7.1 —
  // zero events, synchronously or on any later tick). So the default frame is
  // never mistaken for a move, and a deep-link boot, where the restore is
  // deliberately skipped, cannot overwrite the stored viewport with
  // Switzerland.
  //
  // Every real ``moveend`` is persisted, including the ones the custom-area
  // framing overlay and the place picker drive. Those are places the visitor
  // deliberately navigated to, and a suppression list keyed on transient UI
  // modes would be an abstraction with one caller.
  map.on('moveend', () => {
    const centre = map.getCenter();
    writeStorage(VIEWPORT_STORAGE_KEY, self.pwaViewportCore.serialise({
      lng: centre.lng,
      lat: centre.lat,
      zoom: map.getZoom(),
      bearing: map.getBearing(),
      pitch: map.getPitch(),
    }));
  });

  // In-memory lookup from numeric feature id -> region properties.
  // Numeric because setFeatureState requires a numeric (or numeric-coerceable) id.
  const REGION_LOOKUP = {};

  // SNOW-445: single-point location markers (favourite pins and community
  // observation pins/clusters) must always render ABOVE every other layer —
  // never behind a region fill, an overlay polygon (e.g. bulletin groupings),
  // or a basemap label. MapLibre paints layers in insertion order, and these
  // overlays are lazy-installed at unpredictable times (a polygon overlay
  // toggled on after the pins already exist, or the whole style re-added after
  // a basemap swap), so without this the pins can end up buried. Every install
  // path calls raiseMarkerLayers() at its end to lift the pins back to the top.
  // Listed lowest -> highest: moveLayer() with no beforeId moves a layer to the
  // very top, so the last id in this list ends up topmost.
  const ALWAYS_ON_TOP_MARKER_LAYERS = [
    // SNOW-761: weather symbols sit above region fills and boundaries but
    // below the more personal pin layers, so a favourite star or a
    // community-report pin at the same point is never hidden behind a
    // weather icon.
    'weather-point',
    'community-reports-clusters',
    'community-reports-cluster-count',
    'community-reports-halo',
    'community-reports-point',
    'community-reports-glyph',
    'community-reports-age',
    'favourites-label',
    'favourites-pin',
  ];
  // SNOW-1218: and a route's lines and marks sit above every polygon —
  // the region choropleth, the problem-terrain fill, the bulletin
  // groupings — and under the pins. A route is installed lazily too, and
  // a share arrival installs it before the regions have loaded, which
  // left the choropleth painted over the line. Lifted as one block in the
  // order they are drawn, so the casing stays under its line and the
  // cursor over both. Every layer either route drawing adds is named
  // under one of these two prefixes (route_drawing_core.js's `prefix`).
  // SNOW-1731: and every trip's line at rest, 'trip-lines-', installed
  // among the routes' own layers and lifted with them in that order.
  const ROUTE_LAYER_PREFIXES = ['routes-', 'trip-lines-', 'trip-route-'];
  const raiseRouteLayers = () => {
    // getLayersOrder is MapLibre's own paint order; a copy, so moving a
    // layer while walking it is safe.
    if (typeof map.getLayersOrder !== 'function') return;
    const ids = map.getLayersOrder().filter(
      (id) => ROUTE_LAYER_PREFIXES.some((prefix) => id.startsWith(prefix)),
    );
    for (const id of ids) map.moveLayer(id);
  };
  // The resort pins are lifted over the routes in turn: a pin is a mark
  // the reader orients by, as the transitions and endpoints are, and a
  // line drawn through it would hide it. They stay under the rest — see
  // the note on MARKER_EXCLUSION_LAYERS for why a resort pin is not one
  // of the markers that owns its tap.
  const RESORT_PIN_LAYERS = ['resorts-pin', 'resorts-label'];
  const raiseMarkerLayers = () => {
    raiseRouteLayers();
    for (const id of RESORT_PIN_LAYERS) {
      if (map.getLayer(id)) map.moveLayer(id);
    }
    for (const id of ALWAYS_ON_TOP_MARKER_LAYERS) {
      if (map.getLayer(id)) map.moveLayer(id);
    }
  };

  // SNOW-58: source + layer install, factored out so it can be re-applied
  // after MAP.setStyle() wipes the style. Idempotent — refuses to re-add
  // if the source is still around (defensive, MapLibre normally drops
  // sources during setStyle but this lets a future ``diff`` setStyle
  // strategy land without breaking us).
  // SNOW-54: the fill for permanently-uncovered regions (those the pipeline
  // never rates), keyed on the static ``covered`` property in the
  // regions-fill paint below. It was a flat grey (#b5b5b5) until SNOW-1185:
  // a third of the estate painted solid read as ground the map covers. Those
  // regions are now filtered out unless "Show unsupported regions" is on, and
  // drawn as an outline when it is — TRANSPARENT rather than filtered out of
  // the fill, because the fill is the hit-test target and a shown region has
  // to stay tappable.
  const UNCOVERED_FILL_COLOUR = 'rgba(0, 0, 0, 0)';

  // The choropleth's two blend weights (0.55 resting, 0.85 emphasised) lived
  // here. They were `fill-opacity` values until #625 made them weights
  // against a fixed backdrop; SNOW-656 has taken the fill translucent again,
  // so they are opacity values once more — see REGION_FILL_OPACITY and
  // EMPHASIS_RATIO below, which preserve their ratio.

  // The whole choropleth is TRANSLUCENT — every region, rated or not, painted
  // at half strength so the terrain, roads and place names read through it.
  //
  // This REVERSES docs/decisions/choropleth-blended-not-translucent.md (#625,
  // merged 2026-08-09), which made the fill opaque and baked the translucency
  // into the colours instead. That decision was taken to stop one rating
  // rendering as a different colour on each of the five basemaps: a
  // translucent fill is composited by MapLibre against whatever the basemap
  // draws underneath, and the five draw very different things. Going
  // translucent again brings that drift back, and the ADR needs updating or
  // reversing to match — see the note in this ticket.
  //
  // The colours must be RAW here, not the backdrop-composited ones. The
  // composite already pulls each colour ~45% toward the backdrop; painting
  // that at 0.5 would blend twice and wash every rating out to a pastel.
  // Compositing and translucency are two ways of doing the same job and only
  // one can be in force.
  // The resting opacity is the user's chosen step, held in bulletinsVisibility
  // and AND-ed with any suppression — there is no constant to read. The
  // Bulletins control in the layers menu writes it; `applyBulletinsVisibility`
  // repaints from it.

  // Selection/preview emphasis, which the two blend weights used to carry.
  // With the fill translucent, opacity is the lever instead — the ratio
  // mirrors the old 0.55/0.85 weights so a selected region still reads
  // stronger than its neighbours at every step.
  const EMPHASIS_RATIO = 0.85 / 0.55;

  /**
   * ``fill-opacity`` for the choropleth at a given resting opacity: that
   * value, stepped up for a selected or previewed region, fading from z8.5
   * to a faint trace at z10 (SNOW-1375), and 0 where the problem-terrain
   * layer paints the region's slopes (SNOW-979: the region's flat tint under
   * a problem's own EAWS colour would mix into it). The expression lives in
   * choropleth_core.js, where it is tested.
   *
   * A plain 0 when the resting value is 0 — at the off step there is
   * nothing to emphasise, and a selected region must not be the one thing
   * still painted after the user switched the layer off.
   *
   * In the 3-D view (SNOW-1452) it is a light wash with no fade by zoom,
   * and the edge band below is the stronger outline; ``threeD`` defaults to
   * the live view.
   *
   * @param {number} resting The effective resting opacity, 0–1.
   * @param {boolean} [threeD] Paint for the 3-D view.
   * @returns {Array|number} A MapLibre zoom ``interpolate``, a ``case``, or 0.
   */
  const regionFillOpacity = (resting, threeD = liveView() === '3d') => (
    self.pwaChoroplethCore.regionFillOpacityExpr(resting, EMPHASIS_RATIO, { threeD })
  );

  /**
   * How the sub-level dots are drawn (SNOW-1529): their strength as a share
   * of the fill's and their radius, from MAP_SUBLEVEL_DOT_* on `#map`.
   * Read once. Without dot_core.js there is no dot layer, so the fallback
   * only has to be harmless.
   *
   * @type {{fraction: number, radius: (number|undefined)}}
   */
  const SUBLEVEL_DOTS = self.pwaDotCore
    ? self.pwaDotCore.readSettings(mapEl.dataset)
    : { fraction: 0.25, radius: undefined };

  /**
   * ``fill-opacity`` for the sub-level dots: the fill's own expression at
   * ``SUBLEVEL_DOTS.fraction`` of its resting strength, so the dots fade,
   * wash and emphasise as the fill does without turning solid at the 0.75
   * and 1 steps, where a 3+ in level 4's full red read as a 4.
   *
   * @param {number} resting The effective resting opacity, 0–1.
   * @returns {Array|number}
   */
  const subgradeOpacity = (resting) => regionFillOpacity(
    +(resting * SUBLEVEL_DOTS.fraction).toFixed(4),
  );

  /**
   * The zoom regions-edge was last installed or set to start at; null until
   * it is installed.
   *
   * @type {?number}
   */
  let edgeMinZoom = null;

  /**
   * The edge band's ``line-opacity`` and start zoom for the live view:
   * stronger, and from z9 rather than z10, in 3-D (SNOW-1452).
   *
   * @param {number} resting The effective resting opacity, 0–1.
   * @returns {{opacity: Array|number, minzoom: number}}
   */
  const regionEdgePaint = (resting) => {
    const options = { threeD: liveView() === '3d' };
    return {
      opacity: self.pwaChoroplethCore.regionEdgeOpacityExpr(resting, options),
      minzoom: self.pwaChoroplethCore.regionEdgeMinZoom(options),
    };
  };

  // ``compositeOverBackdrop`` was destructured here for the choropleth's
  // fill colours. The fill is translucent again (see the Bulletins step
  // control), so the colours are raw and nothing in this file composites any
  // more. The helper itself stays in choropleth_core.js — the legend and any
  // other surface wanting "the same colour as the map" still needs it, and
  // the ADR it belongs to has to be settled before it goes.
  //
  // A DEBUG-only ``window.pwaChoroplethOpacity`` slider lived here while the
  // treatment was being chosen. It is gone: the five-step control in the
  // layers menu is the same lever, shipped, so keeping a second one would be
  // two controls writing one value.

  // SNOW-570/SNOW-587: the cached-tiles overlay — one square per tile
  // actually in the pinned cache. Fainter than a download's live grid —
  // this is ambient state the user can leave switched on, not transient
  // feedback demanding attention. Drawn at the band's detail floor, the
  // same zoom the download grid uses, so the two describe the same
  // squares.
  const CACHED_TILES_OPACITY = 0.55;
  const CACHED_TILES_LINE_OPACITY = 0.4;
  const CACHED_TILES_ZOOM = 14;

  // The squares are a diagonal HATCH rather than a flat tint, and that is
  // what lets them share the map with the choropleth: a hatch makes no
  // colour claim, so the danger colour reads through it. The pixels — and
  // the seam invariant that makes them tile — live in
  // static/js/hatch_core.js; see its header. Screen-space at a fixed period
  // (fill-pattern does not scale with zoom), so contiguous downloaded
  // country reads as texture at z6 and as stripes across a single square at
  // z14 — the same mark at both ends.
  const HATCH_CORE = self.pwaHatchCore;

  // The colour of the squares is the identity colour of the basemap they
  // belong to — and, since the overlay shows the ACTIVE basemap's downloads
  // and only those, that is one flat colour resolved per refresh rather
  // than a per-feature expression.
  //
  // It was a MapLibre `match` on each tile's own `basemapKey` for the life
  // of SNOW-645, when the overlay painted every basemap's downloads at
  // once. Hugo's call: two basemaps' squares over the same ground is a
  // picture of nothing anyone asked for — "it should filter to the current
  // basemap, so it never overlays downloads. If you are on Swisstopo and
  // toggle on the downloads it shows Swisstopo downloads. If you then
  // switch maps it honours the toggle and shows the new map downloads."
  // With the tile set filtered in refreshDownloadedOverlay, every feature
  // in it belongs to the active basemap by construction, so the expression
  // had exactly one arm and the `basemapKey` property nothing left to
  // discriminate. Both are gone.
  //
  // basemapIdentityColour(null) — --color-sync-ok — remains the answer for
  // an unresolved basemap: the picker DOM not yet readable, or a template
  // recorded before SNOW-645 wrote keys. That is the same "green matching
  // the sync dots" default the layer is created with, before any tile has
  // been probed at all.

  /**
   * The id of the hatch image for one basemap key. ``null``/unknown gets the
   * fallback image, painted in the same colour ``basemapIdentityColour``
   * falls back to, so the fill and the outline always agree.
   *
   * @param {?string} key A settings.BASEMAP_STYLES key, or null.
   * @returns {string} A map image id.
   */
  const hatchImageId = (key) => `cached-tiles-hatch-${key || 'default'}`;

  /**
   * Resolve any CSS colour string to its `[r, g, b]` channels.
   *
   * A 1×1 canvas fill, because nothing else parses every CSS colour
   * syntax: a `@theme` token in `src/css/main.css` is hex today, but
   * `oklch()` is one Tailwind upgrade away and no amount of
   * string-slicing turns that into three channels.
   *
   * Shared by the downloaded-areas hatch and the route end markers —
   * extracted at the second caller rather than copied a second time, per
   * the design-system rule against a third inline copy.
   *
   * @param {string} colour Any CSS colour value.
   * @returns {Array<number>} `[r, g, b]`, each 0-255.
   */
  const cssColourChannels = (colour) => {
    const probe = document.createElement('canvas');
    probe.width = 1;
    probe.height = 1;
    const ctx = probe.getContext('2d');
    ctx.fillStyle = colour;
    ctx.fillRect(0, 0, 1, 1);
    const [r, g, b] = ctx.getImageData(0, 0, 1, 1).data;
    return [r, g, b];
  };

  /**
   * Build the hatch image for one identity colour, as raw RGBA.
   *
   * @param {string} colour Any CSS colour value.
   * @returns {{width: number, height: number, data: Uint8ClampedArray}}
   *   A MapLibre StyleImage.
   */
  const buildHatchImage = (colour) => {
    const [r, g, b] = cssColourChannels(colour);
    return HATCH_CORE.hatchPixels(r, g, b);
  };

  /**
   * Register the hatch image for one key if the style is not already holding
   * it. ``setStyle`` drops every image along with every layer, so this is
   * called again from both re-install paths rather than once at boot;
   * ``hasImage`` is what makes the repeat calls free.
   *
   * @param {?string} key A settings.BASEMAP_STYLES key, or null.
   * @returns {void}
   */
  const ensureHatchImage = (key) => {
    const id = hatchImageId(key);
    if (map.hasImage(id)) return;
    // pixelRatio 2: the period above is in device pixels, so this is a 6px
    // hatch on screen — fine enough to read as texture, coarse enough that
    // the choropleth colour is visible between the strokes.
    map.addImage(id, buildHatchImage(basemapIdentityColour(key)), { pixelRatio: 2 });
  };

  /**
   * Register the five sub-level dot images, one per EAWS level, each in that
   * level's raw RATING_COLOURS colour (SNOW-1529). A "3-" is dotted with
   * ``subgrade-2`` (level 2's yellow), a "3+" with ``subgrade-4``.
   *
   * Like the hatch, ``setStyle`` drops every image, so this runs on every
   * install of the regions layers, before the layer that names them;
   * ``hasImage`` makes the repeats free. The colours are hex literals, so
   * they are split here rather than through a canvas.
   *
   * @returns {void}
   */
  const ensureSubgradeImages = () => {
    const DOT_CORE = self.pwaDotCore;
    if (!DOT_CORE) return false;
    for (let level = 1; level <= 5; level += 1) {
      const id = self.pwaChoroplethCore.subgradeImageId(level);
      if (map.hasImage(id)) continue;
      const hex = RATING_COLOURS[INT_TO_RATING[level]];
      const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));
      // pixelRatio 2: dot_core's sizes are device pixels.
      map.addImage(id, DOT_CORE.dotPixels(r, g, b, SUBLEVEL_DOTS.radius), { pixelRatio: 2 });
    }
    return true;
  };

  // The (feature id, pattern) pairs region-subgrades was last given, so
  // refreshRegionLabels re-sends the geometry only when the dotted set
  // changes. Reset to null whenever the source is (re)created.
  let lastSubgradeKey = null;
  // The same for region-labels: every rating paint lands in
  // refreshRegionLabels, and a geojson source handed new data while its
  // tiles are still parsing can leave them reloading for good, so the map
  // never reports itself loaded. Reset to null whenever the source is
  // (re)created.
  let lastRegionLabelKey = null;

  // SNOW-478: the text-font every overlay symbol layer we add uses. MapLibre
  // resolves glyphs against the *active basemap style's* single ``glyphs`` URL,
  // so an overlay label can only use a font that basemap's glyph server serves.
  // Basemaps ship different fonts (openfreemap → Noto Sans; swisstopo →
  // Frutiger Neue; IGN / basemap.at → their own), so a hardcoded font 404s on
  // every basemap that doesn't host it — the bug this fixes. Instead the font is
  // derived from the active basemap at style-load time (see deriveOverlayTextFont)
  // so overlay labels both resolve against the current glyph server AND match the
  // basemap's own typography. Seeded to the Noto Sans fallback; overwritten
  // before the first install on every style by the load / styledata handlers.
  const FALLBACK_TEXT_FONT = ['Noto Sans Regular'];
  let overlayTextFont = FALLBACK_TEXT_FONT;

  // SNOW-478: pick a font stack the active basemap style itself declares, so it
  // is guaranteed served by that basemap's glyph server. Walks every ``symbol``
  // layer's ``text-font`` and tallies the concrete font stacks it references —
  // both the common literal form (``["Frutiger Neue Condensed Regular"]``) and
  // the ``["literal", [...]]`` stacks nested inside a data-driven expression
  // (e.g. swisstopo's ``["match", ["get","class"], …]`` label fonts). Only a
  // ``literal``'s argument is treated as a stack, never an arbitrary all-string
  // array, so expression operands like ``["get","class"]`` are not misread. The
  // most-used stack (the basemap's dominant label font) wins; ``FALLBACK_TEXT_FONT``
  // only if the style declares none (openfreemap declares Noto Sans, so the
  // default basemap keeps its current look).
  //
  // Limitation: "most-used" assumes the modal font is a regular body/label
  // weight — true for all five current basemaps. A future basemap whose modal
  // font is a display/condensed variant would push that variant onto our
  // labels; harmless (it still resolves against the glyph server) but a style
  // mismatch worth revisiting if a new basemap trips it.
  const collectFontStacks = (node, out, topLevel) => {
    if (!Array.isArray(node)) return;
    if (topLevel && node.length && node.every((v) => typeof v === 'string')) {
      out.push(node);
      return;
    }
    if (
      node[0] === 'literal'
      && Array.isArray(node[1])
      && node[1].length
      && node[1].every((v) => typeof v === 'string')
    ) {
      out.push(node[1]);
      return;
    }
    for (const child of node) collectFontStacks(child, out, false);
  };
  const deriveOverlayTextFont = () => {
    let style;
    try {
      style = map.getStyle();
    } catch (_err) {
      return FALLBACK_TEXT_FONT;
    }
    const stacks = [];
    for (const layer of (style && style.layers) || []) {
      if (layer.type !== 'symbol') continue;
      const textFont = layer.layout && layer.layout['text-font'];
      if (textFont) collectFontStacks(textFont, stacks, true);
    }
    const counts = new Map();
    let best = null;
    let bestCount = 0;
    for (const stack of stacks) {
      const key = JSON.stringify(stack);
      const next = (counts.get(key) || 0) + 1;
      counts.set(key, next);
      if (next > bestCount) {
        best = stack;
        bestCount = next;
      }
    }
    return best || FALLBACK_TEXT_FONT;
  };

  const installRegionsLayers = (geojson) => {
    // Fully installed already — the choropleth fill layer is the sentinel,
    // not the source. A setStyle can (in some MapLibre paths) drop our
    // layers while leaving the 'regions' source behind; keying the guard on
    // the source alone then wrongly skips re-adding the layers, stranding
    // the micro-region overlay with no way back (the reported bug). Rebuild
    // from a lingering source-without-layers rather than early-returning.
    if (map.getLayer('regions-fill')) return;
    if (map.getSource('regions')) {
      for (const id of [
        'regions-fill', 'regions-line', 'regions-line-unsupported', 'regions-line-selected',
        // SNOW-570/SNOW-587: the cached-tiles overlay is installed below,
        // so it has to come off here — a re-install over a surviving
        // layer throws.
        'cached-tiles-fill', 'cached-tiles-line', 'cached-tiles-line-elsewhere',
        'regions-label',
        // SNOW-1375: the edge band and the level label.
        'regions-edge', 'regions-level-label',
      ]) {
        if (map.getLayer(id)) map.removeLayer(id);
      }
      map.removeSource('regions');
    }
    // SNOW-1529: the sub-level dots have their own source; a layer left on
    // it would make removeSource throw.
    if (map.getLayer('regions-subgrade')) map.removeLayer('regions-subgrade');
    if (map.getSource('region-subgrades')) map.removeSource('region-subgrades');
    if (map.getSource('region-labels')) map.removeSource('region-labels');
    map.addSource('regions', { type: 'geojson', data: geojson });

    // Fill layer — the choropleth.
    //
    // SNOW-239: colour is driven entirely via feature-state ``rating`` —
    // the coalesce(feature-state, properties) fallback has been removed.
    // Every region's rating is written via setFeatureState at boot and
    // on every scrubber/timelapse frame; unset state resolves to null,
    // which falls through the ``match`` arms to the default no_rating colour.
    //
    // SNOW-54: permanently-uncovered regions (static ``covered === false``
    // property from the API) take UNCOVERED_FILL_COLOUR instead of no_rating
    // — transparent since SNOW-1185, so a shown one is an outline.
    // The case checks ``covered`` first; these regions never carry a rating, so
    // ordering is safe and the rating ``match`` handles every covered region.
    //
    // The fill is TRANSLUCENT — see REGION_FILL_OPACITY for what that
    // reverses and what it costs.
    //
    // RAW colours throughout — the backdrop composite is gone. It and the
    // translucency below are two ways of doing the same job (softening the
    // fill), and applying both blends every rating twice: at the old resting
    // weight ``#e0e0e0`` already composited to ``#e8e7e5``, four points off
    // the ``#f2f0ec`` backdrop, and halving that left nothing visible at all.
    const fillColours = [
      'case',
      ['==', ['get', 'covered'], false],
      UNCOVERED_FILL_COLOUR,
      [
        'match',
        ['feature-state', 'rating'],
        'low',          RATING_COLOURS.low,
        'moderate',     RATING_COLOURS.moderate,
        'considerable', RATING_COLOURS.considerable,
        'high',         RATING_COLOURS.high,
        'very_high',    RATING_COLOURS.very_high,
        RATING_COLOURS.no_rating,
      ],
    ];
    // SNOW-656: the fill answers to the "Bulletins" row, not to "Micro
    // regions" — and it is hidden by OPACITY, not by visibility. This layer
    // is the map's hit-test target (``queryRenderedFeatures`` on click and
    // for the hover pointer), and a layer at
    // ``visibility: none`` returns nothing from that query, so switching
    // Bulletins off that way would leave visible borders that cannot be
    // tapped. ``regionsFillLayout`` derives both values from the two rows —
    // see its own docstring for the four-quadrant table, including why the
    // layer IS dropped when neither row is on.
    const fillLayout = BULLETINS_CORE.regionsFillLayout(
      overlayDrawn('l4'), bulletinsVisibility,
    );
    map.addLayer({
      id: 'regions-fill',
      type: 'fill',
      source: 'regions',
      layout: {
        visibility: fillLayout.visibility,
      },
      paint: {
        'fill-color': fillColours,
        'fill-opacity': regionFillOpacity(fillLayout.opacity),
      },
    });
    BASE_LAYER_FILTERS['regions-fill'] = map.getFilter('regions-fill') ?? null;

    // SNOW-1529: SLF's sub-levels, directly above the fill. A region rated
    // "-" or "+" is dotted in the neighbouring level's colour; "=" and a
    // blank suffix stay flat. ``fill-pattern`` cannot read feature-state,
    // so the regions concerned are copied into their own source, rebuilt
    // by refreshRegionLabels with the labels. Opaque dots on a transparent
    // ground, painted at the fill's own opacity expression, so the Bulletin
    // step applies once and the dots fade by zoom (and in 3-D wash) exactly
    // as the colour under them does.
    // Without dot_core.js there are no images to name, and a fill-pattern
    // layer over missing images draws nothing but warnings: leave it out.
    lastSubgradeKey = null;
    if (ensureSubgradeImages()) {
      map.addSource('region-subgrades', {
        type: 'geojson',
        data: { type: 'FeatureCollection', features: [] },
      });
      map.addLayer({
        id: 'regions-subgrade',
        type: 'fill',
        source: 'region-subgrades',
        layout: {
          visibility: fillLayout.visibility,
        },
        paint: {
          'fill-pattern': ['get', 'pattern'],
          'fill-opacity': subgradeOpacity(fillLayout.opacity),
        },
      });
      BASE_LAYER_FILTERS['regions-subgrade'] = null;
    }

    // SNOW-1375: from z10, a band of the region's colour just inside its
    // edge, where the fill has faded to a trace. Same colours as the fill,
    // scaled by the same opacity step, and 0 where the region's slopes are
    // painted. A positive offset on a polygon is an inset (MapLibre's
    // line-offset), and the regions payload serves one consistent winding
    // (RFC 7946) so every region's band lands on its own side.
    const edgePaint = regionEdgePaint(fillLayout.opacity);
    edgeMinZoom = edgePaint.minzoom;
    map.addLayer({
      id: 'regions-edge',
      type: 'line',
      source: 'regions',
      minzoom: edgePaint.minzoom,
      layout: {
        visibility: fillLayout.opacity > 0 ? 'visible' : 'none',
        'line-join': 'round',
      },
      paint: {
        'line-color': fillColours,
        'line-width': self.pwaChoroplethCore.EDGE_WIDTH_PX,
        'line-offset': self.pwaChoroplethCore.EDGE_OFFSET_PX,
        'line-opacity': edgePaint.opacity,
      },
    });
    BASE_LAYER_FILTERS['regions-edge'] = null;

    // Outline — base unselected ring.
    //
    // SNOW-105: round joins and caps so the ring's start/end vertex doesn't
    // expose a butt-capped seam at high zoom — the visible "missing closing
    // edge" reported on every region past city zoom was that seam, not an
    // open ring (data is closed at every layer). The third interpolation
    // stop pins the width at 0.6 px past z9 so linear extrapolation doesn't
    // fade the line out to zero by z13.
    //
    // SNOW-174: the selected-state paint has been moved to a dedicated
    // ``regions-line-selected`` layer below. This lets us use a heavier,
    // blurred stroke without fighting interpolation nesting constraints, and
    // the dedicated layer stacks above this one in the layer order so it
    // always paints on top of the base ring.
    map.addLayer({
      id: 'regions-line',
      type: 'line',
      source: 'regions',
      layout: {
        visibility: overlayDrawn('l4') ? 'visible' : 'none',
        'line-join': 'round',
        'line-cap': 'round',
      },
      paint: {
        'line-color': 'rgba(0,0,0,0.25)',
        // Zoom-interpolated width; third stop prevents linear extrapolation
        // from fading the line out past z9.
        'line-width': [
          'interpolate', ['linear'], ['zoom'],
          5,  1.2,
          9,  0.6,
          22, 0.6,
        ],
      },
    });
    BASE_LAYER_FILTERS['regions-line'] = map.getFilter('regions-line') ?? null;

    // SNOW-1196: the outline of a region no provider has ever rated, drawn
    // DASHED so "never forecast" reads differently from "no bulletin
    // today" — both had been the same thin solid ring round a fill that is
    // grey on an unrated day and clear on an unsupported region, which at
    // half strength over a basemap is not a difference anyone sees. Its own
    // layer because MapLibre 4 cannot drive ``line-dasharray`` from data;
    // regions-line now draws covered regions only. Hidden with the rest of
    // the uncovered estate until "Show unsupported regions" is on
    // (applyCountryFilters), and with the micro-region boundaries (l4).
    map.addLayer({
      id: 'regions-line-unsupported',
      type: 'line',
      source: 'regions',
      filter: ['==', ['get', 'covered'], false],
      layout: {
        visibility: overlayDrawn('l4') ? 'visible' : 'none',
        'line-join': 'round',
      },
      paint: {
        'line-color': 'rgba(0,0,0,0.45)',
        'line-width': [
          'interpolate', ['linear'], ['zoom'],
          5,  1.2,
          9,  0.8,
          22, 0.8,
        ],
        'line-dasharray': [3, 2],
      },
    });
    BASE_LAYER_FILTERS['regions-line-unsupported'] = map.getFilter('regions-line-unsupported') ?? null;

    // SNOW-174: dedicated selection-emphasis layer. A separate layer beats
    // a case expression inside interpolate because MapLibre's style spec
    // prohibits feature-state expressions as interpolate stop values, and
    // a standalone layer lets us add line-blur (impossible inside a case).
    // Added immediately after regions-line so it sits above the base ring
    // but below the overlay tiers (sub-regions-line, major-regions-line).
    //
    // SNOW-172: MapLibre v4 rejects feature-state expressions inside layer
    // filters entirely — "feature-state data expressions are not supported
    // with filters."  Selection visibility is driven via line-opacity in
    // paint instead.  The layer renders all features but is transparent
    // (opacity 0) unless the feature-state 'selected' flag is true.  No
    // filter is set, so applyCountryFilters leaves this layer alone.
    map.addLayer({
      id: 'regions-line-selected',
      type: 'line',
      source: 'regions',
      layout: {
        'line-join': 'round',
        'line-cap': 'round',
      },
      paint: {
        'line-color': '#1a1a1a',
        // Soft halo so the outline reads against any choropleth fill colour.
        'line-blur': 0.5,
        // Width tapers with zoom, and the opacity shows only selected
        // features (opacity 0 hides the rest without a filter, which cannot
        // reference feature-state) and recedes while a route is open
        // (choropleth_core.js, 2026-10-19).
        ...self.pwaChoroplethCore.selectedOutlinePaint(
          !!window.pwaRouteRail?.isOpen?.(),
        ),
      },
    });
    // No BASE_LAYER_FILTERS entry for regions-line-selected: it has no filter
    // (selection is paint-driven), so applyCountryFilters skips it entirely.

    // SNOW-570/SNOW-587: the downloaded-tiles overlay — one square per tile
    // actually in the pinned cache, at the band's detail floor. Derived from
    // the cache ALONE — no stored record involved — so it cannot drift from
    // what is on disk: eviction, a basemap swap and Clear Site Data all
    // change the answer, and all of them show up here for free.
    //
    // SNOW-645 review: no longer a layers-menu row — its visibility is now
    // an "Available offline" toggle INSIDE the "Manage downloads" sheet
    // (downloadedOverlayVisible, written only by window.pwaDownloadedOverlay's
    // show()/hide()). The layer is still installed whether or not that is
    // switched on right now — a style swap mid-session reinstalls it with
    // everything else rather than leaving show()/hide() pointing at a layer
    // that isn't there.
    if (!map.getSource('cached-tiles')) {
      map.addSource('cached-tiles', {
        type: 'geojson',
        data: { type: 'FeatureCollection', features: [] },
      });
    }
    // The pattern below names this image, and a `fill-pattern` pointing at an
    // image the style does not hold paints nothing — so it is registered
    // before the layer that uses it, on every re-install.
    ensureHatchImage(null);
    map.addLayer({
      id: 'cached-tiles-fill',
      type: 'fill',
      source: 'cached-tiles',
      // SNOW-857: the hatch is the ACTIVE basemap's mark. Declared here as
      // well as re-applied on every refresh, so a layer re-installed by a
      // style swap is never briefly hatching another basemap's tiles in
      // this one's colour before the refresh lands.
      filter: ['==', ['get', 'here'], true],
      layout: { visibility: downloadedOverlayVisible ? 'visible' : 'none' },
      paint: {
        // No tiles painted yet at (re)install time, and the active basemap's
        // template is not necessarily resolvable this early — the fallback
        // hatch. refreshDownloadedOverlay repaints this in the active
        // basemap's own identity colour as soon as it can read one.
        'fill-pattern': hatchImageId(null),
        'fill-opacity': CACHED_TILES_OPACITY,
      },
    });
    map.addLayer({
      id: 'cached-tiles-line',
      type: 'line',
      source: 'cached-tiles',
      // SNOW-857: the ACTIVE basemap's tiles only. Its companion below
      // draws the others, and the two cannot share a layer because they
      // need opposite opacity rules — see that layer's comment.
      filter: ['==', ['get', 'here'], true],
      layout: {
        visibility: downloadedOverlayVisible ? 'visible' : 'none',
        'line-join': 'round',
        'line-cap': 'round',
      },
      paint: {
        'line-color': basemapIdentityColour(null),
        'line-width': 0.75,
        // Same reasoning as the download grid's own gridlines: a few
        // thousand sub-pixel outlines read as a mesh, so they fade out as
        // the squares shrink on screen.
        'line-opacity': [
          'interpolate',
          ['linear'],
          ['zoom'],
          CACHED_TILES_ZOOM + DOWNLOAD_PROGRESS_GRID_FADE_START,
          0,
          CACHED_TILES_ZOOM + DOWNLOAD_PROGRESS_GRID_FADE_END,
          CACHED_TILES_LINE_OPACITY,
        ],
      },
    });
    // SNOW-857: "downloaded, but for a different basemap" — the overlay's
    // half of the roundel's 'other-basemap' ring. Outline only, in the
    // colour of the basemap it was downloaded UNDER, and never a fill:
    // SNOW-645's "two basemaps' squares over the same ground is a picture
    // of nothing anyone asked for" is about two FILLS and still stands.
    //
    // A separate layer rather than a filter on the one above, because the
    // fade is exactly wrong here. Up there an outline is an accent ON a
    // hatch, so letting it drop out below z12 removes a mesh and loses
    // nothing — the hatch still says "downloaded". Here the outline is the
    // ONLY mark the tile gets, so the same fade would make every
    // other-basemap download invisible below z10 and faint to z12 — which
    // is precisely the zoomed-out view SNOW-856 made worth reading. So it
    // holds a constant opacity, and at low zoom a contiguous downloaded
    // area reads as a block of its basemap's colour rather than a mesh,
    // because there is no hatch underneath for it to interfere with.
    map.addLayer({
      id: 'cached-tiles-line-elsewhere',
      type: 'line',
      source: 'cached-tiles',
      filter: ['==', ['get', 'here'], false],
      layout: {
        visibility: downloadedOverlayVisible ? 'visible' : 'none',
        'line-join': 'round',
        'line-cap': 'round',
      },
      paint: {
        'line-color': basemapIdentityColour(null),
        'line-width': 0.75,
        'line-opacity': CACHED_TILES_LINE_OPACITY,
      },
    });

    // Labels — only from zoom 8.5 up, to avoid clutter at country view.
    map.addLayer({
      id: 'regions-label',
      type: 'symbol',
      source: 'regions',
      minzoom: 8.5,
      // SNOW-1375: from z10 the level label below carries the name.
      maxzoom: self.pwaChoroplethCore.EDGE_MIN_ZOOM,
      layout: {
        visibility: overlayDrawn('l4') ? 'visible' : 'none',
        'text-field': ['get', 'name'],
        'text-font': overlayTextFont,
        'text-size': 11,
        'text-allow-overlap': false,
      },
      paint: {
        'text-color': '#2a2a2a',
        'text-halo-color': 'rgba(255,255,255,0.85)',
        'text-halo-width': 1.2,
      },
    });
    BASE_LAYER_FILTERS['regions-label'] = map.getFilter('regions-label') ?? null;

    // SNOW-1375: the level label, "3 · Martigny-Verbier", from z10. Its own
    // point source because text-field cannot read feature-state, where the
    // rating lives; refreshRegionLabels rebuilds it when a day is painted
    // and when the painted-slopes set changes.
    lastRegionLabelKey = null;
    map.addSource('region-labels', {
      type: 'geojson',
      data: { type: 'FeatureCollection', features: [] },
    });
    map.addLayer({
      id: 'regions-level-label',
      type: 'symbol',
      source: 'region-labels',
      minzoom: self.pwaChoroplethCore.EDGE_MIN_ZOOM,
      filter: ['!=', ['get', 'painted'], true],
      layout: {
        visibility: fillLayout.opacity > 0 ? 'visible' : 'none',
        'text-field': ['get', 'text'],
        'text-font': overlayTextFont,
        'text-size': 12,
        'text-allow-overlap': false,
      },
      paint: {
        'text-color': '#1a1916',
        'text-halo-color': 'rgba(255,255,255,0.9)',
        'text-halo-width': 1.4,
      },
    });
    BASE_LAYER_FILTERS['regions-level-label'] = map.getFilter('regions-level-label') ?? null;
    refreshRegionLabels();
    raiseMarkerLayers();
    // SNOW-656: mirror the Bulletins step onto the menu control. The layers
    // above were just built from ``bulletinsVisibility``, but the control is
    // server-rendered with the default step pre-checked — so without this a
    // device with a stored step paints at that step while the menu still
    // shows 50%, and the two only agree once the user touches something.
    // Cheap and idempotent, so it runs on every (re)install rather than only
    // the first.
    applyBulletinsVisibility();
  };

  // SNOW-59: install the L1 / L2 outline overlays plus their labels.
  //
  // Outline-only (no fill) so the L4 choropleth underneath stays
  // visible. Each tier also has a symbol layer; the three label tiers
  // (L1 / L2 / L4) hand off to each other based on map zoom so only
  // one set of names is ever painted at a time:
  //
  //   zoom 5  → 7    L1 (major) labels
  //   zoom 7  → 8.5  L2 (sub) labels
  //   zoom 8.5 → max L4 (regions-label, declared in installRegionsLayers)
  //
  // Outlines themselves don't band by zoom — once the user toggles a
  // tier on it stays drawn at all zooms. Only the labels rotate, which
  // keeps the map readable while the outlines preserve the spatial
  // hierarchy across zooms.
  //
  // Visibility on the line + label layers is controlled per-tier by
  // ``overlayState`` and applied at install time; toggle clicks call
  // ``setLayoutProperty`` on both layer ids.
  const installOverlayLayers = (majorGeojson, subGeojson) => {
    if (subGeojson && !map.getSource('sub-regions')) {
      map.addSource('sub-regions', { type: 'geojson', data: subGeojson });
      map.addLayer({
        id: 'sub-regions-line',
        type: 'line',
        source: 'sub-regions',
        layout: {
          visibility: overlayDrawn('l2') ? 'visible' : 'none',
          // SNOW-105: rounded join/cap to hide the closing-vertex seam.
          'line-join': 'round',
          'line-cap': 'round',
        },
        paint: {
          'line-color': '#0c447c',
          'line-width': 1.4,
          'line-opacity': 0.9,
        },
      });
      BASE_LAYER_FILTERS['sub-regions-line'] = map.getFilter('sub-regions-line') ?? null;
      map.addLayer({
        id: 'sub-regions-label',
        type: 'symbol',
        source: 'sub-regions',
        minzoom: 7,
        maxzoom: 8.5,
        layout: {
          visibility: overlayDrawn('l2') ? 'visible' : 'none',
          'text-field': ['get', 'name_en'],
          'text-font': overlayTextFont,
          'text-size': 12,
          'text-allow-overlap': false,
          'text-padding': 4,
        },
        paint: {
          'text-color': '#0c447c',
          'text-halo-color': 'rgba(255,255,255,0.92)',
          'text-halo-width': 1.4,
        },
      });
      BASE_LAYER_FILTERS['sub-regions-label'] = map.getFilter('sub-regions-label') ?? null;
    }
    if (majorGeojson && !map.getSource('major-regions')) {
      map.addSource('major-regions', { type: 'geojson', data: majorGeojson });
      map.addLayer({
        id: 'major-regions-line',
        type: 'line',
        source: 'major-regions',
        layout: {
          visibility: overlayDrawn('l1') ? 'visible' : 'none',
          // SNOW-105: rounded join/cap to hide the closing-vertex seam.
          'line-join': 'round',
          'line-cap': 'round',
        },
        paint: {
          'line-color': '#7a1f1f',
          'line-width': 2.4,
          'line-opacity': 0.95,
        },
      });
      BASE_LAYER_FILTERS['major-regions-line'] = map.getFilter('major-regions-line') ?? null;
      map.addLayer({
        id: 'major-regions-label',
        type: 'symbol',
        source: 'major-regions',
        minzoom: 5,
        maxzoom: 7,
        layout: {
          visibility: overlayDrawn('l1') ? 'visible' : 'none',
          'text-field': ['get', 'name_en'],
          'text-font': overlayTextFont,
          'text-size': 14,
          'text-allow-overlap': false,
          'text-padding': 6,
        },
        paint: {
          'text-color': '#7a1f1f',
          'text-halo-color': 'rgba(255,255,255,0.92)',
          'text-halo-width': 1.6,
        },
      });
      BASE_LAYER_FILTERS['major-regions-label'] = map.getFilter('major-regions-label') ?? null;
    }
    raiseMarkerLayers();
  };

  // SNOW-78: install the resorts pin layer. Filled circles above the L4
  // choropleth so the pins are readable against the colour fill, with a
  // zoom-banded label layer for resort names at higher zooms.
  //
  // Pin colour is a neutral dark token rather than an EAWS rating colour
  // so resort pins read as a separate layer of information rather than
  // implying a per-resort danger rating (which we don't have — pins
  // inherit their parent region's bulletin via click-through). Halo +
  // white stroke keep the pin readable on every basemap and rating fill.
  //
  // SNOW-543: pin size is the resort's curated ``tier``.
  //
  // SNOW-1504: resorts are not a switchable layer. Both layers are always
  // visible and draw only the resorts in ``resortsDrawnFilter``: the
  // reader's saved ones and the one they asked for
  // (docs/decisions/resorts-are-not-a-map-layer.md).
  // Rule 8 (paintPointSelection, below): what the place and weather sheets
  // show, as their events last said; null while closed.
  let openPlaceSheet = null;
  let openWeatherSheet = null;
  const installResortsLayer = (geojson) => {
    if (!geojson || map.getSource('resorts')) return;
    map.addSource('resorts', { type: 'geojson', data: geojson });
    map.addLayer({
      id: 'resorts-pin',
      type: 'circle',
      source: 'resorts',
      filter: resortsDrawnFilter(),
      layout: {
        visibility: 'visible',
      },
      paint: {
        // SNOW-543: radius carries the curated tier, so Zermatt and a
        // one-lift village hill stop reading as equally important. Tier is
        // matched inside each zoom stop rather than multiplying a base
        // radius, because MapLibre interpolates between the stop *values* —
        // a per-tier stop set keeps the ramp linear for every tier.
        //
        // Colour deliberately stays constant: it is reserved for the
        // orthogonal "kind of resort" axis (touring / piste / freeride) and
        // spending both channels on tier would be redundant. The map's
        // colour budget is already committed to the danger scale, which is
        // the one colour language users are meant to read precisely.
        'circle-radius': [
          'interpolate', ['linear'], ['zoom'],
          5, ['match', ['get', 'tier'], 'CORE', 4.5, 'MINOR', 2, 3],
          9, ['match', ['get', 'tier'], 'CORE', 7, 'MINOR', 3.5, 5],
          12, ['match', ['get', 'tier'], 'CORE', 9.5, 'MINOR', 5, 7],
        ],
        // A pinned (favourited) resort is the one exception, drawn in the
        // favourites blue (SNOW-1229) — applyResortPinFilter sets the
        // expression; this is the colour before any favourites are known.
        'circle-color': RESORT_PIN_COLOUR,
        'circle-stroke-color': '#ffffff',
        'circle-stroke-width': 1.5,
        'circle-opacity': 0.95,
      },
    });
    // Resort labels read as a *quieter* layer than the region labels.
    // At the zooms they overlap, region names are the primary wayfinding
    // text (11 px, near-black), so resort labels go smaller (10 px),
    // muted grey, with widened letter-spacing so they read as
    // points-of-interest annotations rather than competing region names.
    // Raised minzoom (10) keeps them off-screen until the map is
    // genuinely zoomed in, avoiding mid-zoom clutter where region
    // labels are still doing the heavy lifting.
    map.addLayer({
      id: 'resorts-label',
      type: 'symbol',
      source: 'resorts',
      minzoom: 10,
      filter: resortsDrawnFilter(),
      layout: {
        visibility: 'visible',
        'text-field': ['get', 'name'],
        'text-font': overlayTextFont,
        'text-size': 10,
        'text-letter-spacing': 0.05,
        'text-allow-overlap': false,
        'text-offset': [0, 0.9],
        'text-anchor': 'top',
        'text-padding': 4,
      },
      paint: {
        'text-color': '#5a5a5a',
        'text-halo-color': 'rgba(255,255,255,0.95)',
        'text-halo-width': 1.4,
      },
    });
    raiseMarkerLayers();
    // Weather symbols step aside for a resort pin only once the pins exist
    // (weatherDataForCurrentView), and the two overlays load in either
    // order — so pins arriving after the symbols move them.
    refreshWeatherSourceData();
    // Re-apply in case favourites data (and therefore favouritedResortIds)
    // was already known before this layer installed — and read it if not,
    // since with the favourites overlay off nothing else will.
    applyResortPinFilter();
    loadFavouritesFeed();
    // Rule 8: a re-installed layer is drawn at full strength; an open
    // pin is lit again.
    if (openPlaceSheet) paintPointSelection();
  };

  // Slugs of the resorts the current user has favourited — "pinned
  // resorts". SNOW-1229 reversed SNOW-499's drawing of them: a pinned resort
  // was hidden from the resorts layers and drawn as a favourite star; it is
  // now its own resort dot in the favourites blue, always drawn
  // (applyResortPinFilter, SNOW-1504), and the favourites layer draws
  // dropped pins only. Recomputed from the favourites FeatureCollection
  // whenever it changes (installFavouritesLayer, the
  // snowdesk:favourites-changed handler, search's own read), and added to
  // at once by an offline star (snowdesk:favourite-pending).
  let favouritedResortIds = [];
  // The same favourites' feature properties, for search's "Pinned resorts"
  // (search_core.buildPinnedResortEntries). Null until a favourites feed
  // has been read — by the layer, its refetch, or loadFavouritesFeed when
  // the layer is off and never fetched one.
  let favouritesFeedProps = null;
  // Resorts starred offline and not yet confirmed by a refetch. Merged into
  // every resync, so re-installing the favourites layer from the older
  // cached feed (a basemap swap does) keeps their dots blue; cleared by the
  // authoritative refetch in the snowdesk:favourites-changed handler.
  let pendingResortSlugs = [];
  // SNOW-1504: the slug of the one resort the reader asked for — a search
  // pick, a region's "Resorts in this region", the resort page's "See on
  // the map" or a tapped dot — set by openResortSheet and cleared when the
  // place sheet moves off that resort (snowdesk:place-sheet-changed). Its
  // dot is drawn alongside the saved ones; null when none was asked for.
  /** @type {?string} */
  let selectedResortSlug = null;

  /**
   * Broadcast that one of the three roundel-owned overlays has changed
   * whether it is drawn on the map.
   *
   * SNOW-658: the downloads, favourites and field-observation roundels each
   * carry a visible "my overlay is on the map" state, and one signal drives
   * all three (static/js/map_roundel_overlay_state.js) rather than three
   * hand-rolled ones — three separate signals is how the roundels diverged
   * in the first place. No detail: the listener re-reads all three bridges'
   * ``isVisible()``, so this only has to say "something moved", and a
   * fourth overlay needs no new event.
   *
   * Fired from every writer of any of the three, and — since SNOW-658's
   * review made ``isVisible()`` answer from paint rather than from the
   * preference — from everything that changes what is DRAWN without the
   * preference moving at all: ``showDownloadedOverlay`` /
   * ``hideDownloadedOverlay`` (via ``announceDownloadedOverlay``),
   * ``showPanelOverlay`` /
   * ``hidePanelOverlay``, the settle of a lazy ``snowdesk:overlay-load``
   * (success and failure alike), ``installFavouritesLayer`` /
   * ``installCommunityReportsLayer``, once at boot when the bridges are
   * published, and again after the ``styledata`` handler a basemap swap runs
   * has re-installed the layers. static/js/map_placement_focus.js dispatches
   * the same event directly — it hides every app layer without going through
   * any bridge, so it is a writer of all three at once.
   *
   * Declared up here beside ``layerPainted`` rather than beside the bridges
   * at the foot of this IIFE: the install functions below call it, and a
   * ``const`` referenced before its own line has run is a temporal-dead-zone
   * throw waiting for the first caller that runs at parse time.
   *
   * @returns {void}
   */
  const announceOverlayVisibility = () => {
    document.dispatchEvent(new CustomEvent('snowdesk:overlay-visibility-changed'));
  };

  /**
   * Whether one layer is currently painted on the map.
   *
   * SNOW-658: the one place this question is answered, because it is asked
   * from the three overlay bridges' ``isVisible()`` at the foot of this IIFE. A layer that
   * was never installed (a lazy overlay whose fetch has not landed, or
   * failed) is not painted, which is why the ``getLayer`` guard is part of
   * the answer rather than a defensive wrapper around it.
   *
   * @param {string} layerId - A MapLibre layer id.
   * @returns {boolean} True when the layer exists and is not hidden.
   */
  const layerPainted = (layerId) =>
    !!map.getLayer(layerId) &&
    map.getLayoutProperty(layerId, 'visibility') !== 'none';

  /**
   * The slugs of the resorts drawn on the map: the saved ones, and the one
   * the reader asked for (SNOW-1504).
   *
   * @returns {string[]}
   */
  const resortsDrawnIds = () => (
    selectedResortSlug && !favouritedResortIds.includes(selectedResortSlug)
      ? favouritedResortIds.concat([selectedResortSlug])
      : favouritedResortIds.slice()
  );

  /**
   * Which resort dots and names draw: the saved resorts and the one asked
   * for, at every zoom (SNOW-1504). No other resort is drawn.
   *
   * Applied to both resorts-pin and resorts-label, and rebuilt whenever
   * either set changes. A filter rather than a zero opacity so a hidden dot
   * cannot be tapped. The weather symbols read the same set
   * (resortsDrawnNow).
   *
   * @returns {Array} A MapLibre filter expression.
   */
  const resortsDrawnFilter = () => ['in', ['get', 'id'], ['literal', resortsDrawnIds()]];

  /**
   * The resorts whose dots are drawn, as a FeatureCollection (or null when
   * there is no feed to read).
   *
   * @param {{type: string, features: Array<Object>}|null} collection
   * @returns {{type: string, features: Array<Object>}|null}
   */
  const resortsDrawnNow = (collection) => {
    if (!collection || !Array.isArray(collection.features)) return null;
    const drawn = resortsDrawnIds();
    return {
      ...collection,
      features: collection.features.filter(
        (feature) => drawn.includes(feature && feature.properties && feature.properties.id),
      ),
    };
  };

  /**
   * Draw the saved resorts and the one asked for, and paint each saved
   * resort's dot in the favourites blue (SNOW-1229, SNOW-1504).
   *
   * Sets ``resortsDrawnFilter`` on both resort layers and a data-driven
   * ``circle-color`` on resorts-pin, both rebuilt from
   * ``favouritedResortIds`` and ``selectedResortSlug`` whenever either
   * changes. Independent of the favourites overlay: the Favourites panel's
   * "Show on the map" governs the dropped pins it lists and nothing else.
   *
   * @returns {void}
   */
  const applyResortPinFilter = () => {
    if (!map.getLayer('resorts-pin')) return;
    const filter = resortsDrawnFilter();
    map.setFilter('resorts-pin', filter);
    if (map.getLayer('resorts-label')) map.setFilter('resorts-label', filter);
    // The drawn set is which weather symbols step aside (resortsDrawnNow):
    // re-project them now, not at the next pan.
    refreshWeatherSourceData();
    map.setPaintProperty(
      'resorts-pin',
      'circle-color',
      favouritedResortIds.length
        ? ['case',
          ['in', ['get', 'id'], ['literal', favouritedResortIds]], MARKER_FAVOURITE_COLOUR,
          RESORT_PIN_COLOUR]
        : RESORT_PIN_COLOUR,
    );
  };

  // SNOW-1504: the place sheet moved — to another place, or closed. The
  // resort asked for stays drawn only while its own sheet is the one open;
  // a saved resort stays drawn through favouritedResortIds whatever this
  // says.
  document.addEventListener('snowdesk:place-sheet-changed', (ev) => {
    if (selectedResortSlug === null) return;
    const detail = /** @type {CustomEvent} */ (ev).detail;
    if (detail && detail.kind === 'resort' && String(detail.id) === selectedResortSlug) return;
    selectedResortSlug = null;
    applyResortPinFilter();
  });

  // ---- One pin or weather symbol selected (design rule 8, 2026-12-04) ----
  //
  // While a pin's place sheet or a symbol's weather sheet is open, that
  // pin or symbol is lit and every other of its kind dims, as a selected
  // route does (route_drawing_core.js `selectionPaint`); which layer gets
  // what is map_point_selection_core.js's. sheet_leader.js draws the
  // leader. The camera stays put.
  //
  // What each sheet shows, as its event last said (declared with the
  // resorts layer, which reads it on a re-install).
  // Each layer's own opacities, read the first time it is painted: keyed
  // by the MapLibre layer object, so a basemap swap's re-installed layer is
  // read afresh and the opacity a close puts back is the drawing's own.
  const ownPointPaint = new WeakMap();

  /**
   * Light the open pin or symbol and dim the rest of its kind, or put
   * every layer back with nothing open.
   *
   * @returns {void}
   */
  const paintPointSelection = () => {
    const drawing = self.pwaRouteDrawingCore;
    const points = self.pwaMapPointSelectionCore;
    if (!map || !drawing || !points || typeof map.setPaintProperty !== 'function') return;
    for (const layer of points.LAYERS) {
      const styleLayer = map.getLayer(layer.id);
      if (!styleLayer) continue;
      let own = ownPointPaint.get(styleLayer);
      if (!own) {
        const properties = drawing.SELECTION_PAINT[layer.type] || [];
        const paint = {};
        for (const property of properties) paint[property] = map.getPaintProperty(layer.id, property);
        own = { id: layer.id, type: layer.type, paint };
        ownPointPaint.set(styleLayer, own);
      }
      const selection = points.selectionFor(layer, openPlaceSheet, openWeatherSheet);
      for (const [id, property, value] of drawing.selectionPaint([own], selection)) {
        map.setPaintProperty(id, property, value);
      }
    }
  };

  document.addEventListener('snowdesk:place-sheet-changed', (ev) => {
    openPlaceSheet = /** @type {CustomEvent} */ (ev).detail || null;
    paintPointSelection();
  });
  document.addEventListener('snowdesk:weather-sheet-changed', (ev) => {
    openWeatherSheet = /** @type {CustomEvent} */ (ev).detail || null;
    paintPointSelection();
  });

  // SNOW-499: recompute favouritedResortIds from a favourites
  // FeatureCollection and repaint the pinned resorts. Called whenever
  // favouritesGeojsonCache is set to a new authoritative payload. The key
  // is the resort SLUG (SNOW-796): favourites.geojson carries it as
  // ``resort_slug`` and resorts.geojson as ``id``, so the exclusion filter
  // compares like with like.
  const syncFavouritedResortIds = (geojson) => {
    favouritedResortIds = [];
    favouritesFeedProps = [];
    if (geojson && Array.isArray(geojson.features)) {
      for (const feature of geojson.features) {
        const resortSlug = feature.properties && feature.properties.resort_slug;
        if (resortSlug != null) favouritedResortIds.push(resortSlug);
        if (feature.properties) favouritesFeedProps.push(feature.properties);
      }
    }
    for (const slug of pendingResortSlugs) {
      if (!favouritedResortIds.includes(slug)) favouritedResortIds.push(slug);
    }
    applyResortPinFilter();
    // A saved resort is drawn with no switch (SNOW-1504), so the resorts
    // feed loads as soon as the reader is known to have one.
    if (favouritedResortIds.length) ensureResortsFeed();
    announceFavouritedResorts();
  };

  /**
   * Say that the pinned resorts may have changed (SNOW-1318), for the
   * place sheet's Save star, which paints from
   * ``window.pwaFavouritedResorts`` rather than from its body.
   *
   * @returns {void}
   */
  const announceFavouritedResorts = () => {
    document.dispatchEvent(new CustomEvent('snowdesk:favourited-resorts-changed'));
  };

  let favouritesFeedLoading = null;
  /**
   * Read the favourites feed when the favourites layer has not (SNOW-1229).
   *
   * The layer is the usual reader, but it loads only while its overlay is
   * on — and both things the feed now also serves do not depend on that
   * switch: a pinned resort's blue dot (asked for at boot and when the
   * resorts layer installs) and search's "Pinned resorts" (asked for on an empty focus).
   * Network first, then the overlay cache the layer writes through to, so a
   * device that has read the feed before still has its pinned resorts
   * offline. Resolves at once when a feed has been read, or for a visitor;
   * a miss on both resolves with nothing read and clears the slot so the
   * next ask tries again.
   *
   * @returns {Promise<void>}
   */
  const loadFavouritesFeed = () => {
    if (favouritesFeedProps !== null || !FAVOURITES_ELIGIBLE || !FAVOURITES_URL) {
      return Promise.resolve();
    }
    if (!favouritesFeedLoading) {
      favouritesFeedLoading = fetch(FAVOURITES_URL)
        .then((r) => (r.ok ? r.json() : null))
        .catch(() => null)
        .then(async (fc) => {
          if (fc) {
            window.pwaMapOverlayCache?.putOverlay('favourites', fc);
            return fc;
          }
          return (await window.pwaMapOverlayCache?.getOverlay('favourites')) || null;
        })
        .then((fc) => {
          // The layer may have landed its own feed meanwhile; that one wins.
          if (fc && favouritesFeedProps === null) syncFavouritedResortIds(fc);
        })
        .catch(() => {})
        .finally(() => {
          favouritesFeedLoading = null;
        });
    }
    return favouritesFeedLoading;
  };

  // SNOW-478: the favourites pin is drawn as an SDF icon image, not a ``★``
  // text glyph. A text glyph is resolved from the active basemap's glyph
  // server, and that server may not carry the ``★`` codepoint (U+2605) —
  // swisstopo's does not, so the old glyph 404'd on every load. An icon image
  // is rendered from a canvas path here and never touches the glyph server, so
  // the star always paints regardless of basemap. Mirrors the SNOW-472
  // community-report flag icon: shared id, SDF mask recoloured per-layer via
  // ``icon-color``.
  const FAVOURITE_STAR_ICON_ID = 'favourite-star';

  // SNOW-478: Font Awesome Free v7.3.1 "star" (solid) path and its viewBox.
  // Licensed CC BY 4.0 (https://fontawesome.com/license/free), Copyright
  // 2026 Fonticons, Inc. — attribution retained here to satisfy the licence.
  // Registered ``sdf: true`` (below) so ``icon-color`` recolours the alpha mask
  // to the favourites blue, exactly as the old ``text-color`` did to the glyph.
  const FAVOURITE_STAR_VIEWBOX = { width: 576, height: 512 };
  const FAVOURITE_STAR_PATH =
    'M316.9 18C311.6 7 300.4 0 288.1 0s-23.4 7-28.8 18L195 150.3 51.4 171.5c-12 ' +
    '1.8-22 10.2-25.7 21.7s-.7 24.2 7.9 32.7L137.8 329 113.2 474.7c-2 12 3 24.2 ' +
    '12.9 31.3s23 8 33.8 2.3l128.3-68.5 128.3 68.5c10.8 5.7 23.9 4.9 33.8-2.3s14.9' +
    '-19.3 12.9-31.3L442.2 329 546.6 225.9c8.6-8.5 11.7-21.2 7.9-32.7s-13.7-19.9' +
    '-25.7-21.7L385.1 150.3 316.9 18z';

  // SNOW-478: build the favourites star as an SDF alpha mask, same technique as
  // the community-report flag it was modelled on — a synchronous canvas fill so the image
  // id exists before addLayer references it (an async map.loadImage would race).
  // The star is centred in a square ``size`` footprint so the default
  // ``icon-anchor: 'center'`` plants it on the feature coordinate, matching the
  // old centred ``★`` glyph.
  const buildFavouriteStarImageData = (pixelRatio) => {
    const size = 20;
    const canvas = document.createElement('canvas');
    canvas.width = size * pixelRatio;
    canvas.height = size * pixelRatio;
    const ctx = canvas.getContext('2d');
    ctx.scale(pixelRatio, pixelRatio);
    const scale = Math.min(
      size / FAVOURITE_STAR_VIEWBOX.width,
      size / FAVOURITE_STAR_VIEWBOX.height,
    );
    ctx.translate(
      (size - FAVOURITE_STAR_VIEWBOX.width * scale) / 2,
      (size - FAVOURITE_STAR_VIEWBOX.height * scale) / 2,
    );
    ctx.scale(scale, scale);
    ctx.fillStyle = '#000000';
    ctx.fill(new Path2D(FAVOURITE_STAR_PATH));
    return ctx.getImageData(0, 0, canvas.width, canvas.height);
  };

  // SNOW-414: install the favourites (saved-pin) layer. Distinct colour + halo
  // from the resort circles so a user's own pins read as a different kind of
  // marker. Idempotent, like installResortsLayer — early-returns if the source
  // already exists so a snowdesk:favourites-changed refresh can call this safely
  // too. SNOW-478: the pin is an SDF icon image (registered here, guarded by
  // hasImage — addImage throws on a duplicate id, and setStyle wipes images on a
  // basemap swap so it must re-register in lockstep with the layer).
  // A feature with no resort: a dropped pin, or an offline one still pending.
  const DROPPED_PIN_FILTER = ['==', ['get', 'resort_slug'], null];

  const installFavouritesLayer = (geojson) => {
    if (!geojson || map.getSource('favourites')) return;
    if (!map.hasImage(FAVOURITE_STAR_ICON_ID)) {
      const pixelRatio = window.devicePixelRatio || 1;
      map.addImage(
        FAVOURITE_STAR_ICON_ID,
        buildFavouriteStarImageData(pixelRatio),
        { sdf: true, pixelRatio },
      );
    }
    favouritesGeojsonCache = geojson;
    // SNOW-499: keep the resorts-layer exclusion filter in sync with
    // whatever favourites data this install carries.
    syncFavouritedResortIds(geojson);
    map.addSource('favourites', { type: 'geojson', data: geojson });
    map.addLayer({
      id: 'favourites-pin',
      type: 'symbol',
      source: 'favourites',
      // SNOW-1229: dropped pins only. A favourited resort is in the feed (it
      // feeds search's "Pinned resorts") but is drawn on resorts-pin,
      // as a blue resort dot — see applyResortPinFilter.
      filter: DROPPED_PIN_FILTER,
      layout: {
        visibility: overlayState.favourites ? 'visible' : 'none',
        'icon-image': FAVOURITE_STAR_ICON_ID,
        'icon-size': 1,
        'icon-allow-overlap': true,
      },
      paint: {
        'icon-color': MARKER_FAVOURITE_COLOUR,
        'icon-halo-color': 'rgba(255,255,255,0.95)',
        'icon-halo-width': 1.6,
        // SNOW-479: an offline-created pin not yet synced carries
        // ``properties.pending: true`` and renders at half opacity so it reads
        // as provisional; server pins (no ``pending``) stay fully opaque.
        // SNOW-478: the pin is now an SDF icon, so this is icon-opacity (was
        // text-opacity when the star was a glyph).
        'icon-opacity': ['case', ['==', ['get', 'pending'], true], 0.5, 1],
      },
    });
    // Favourite labels — zoom-banded like the resort labels, but shown a
    // touch earlier (minzoom 8) since there are far fewer of them per user.
    map.addLayer({
      id: 'favourites-label',
      type: 'symbol',
      source: 'favourites',
      filter: DROPPED_PIN_FILTER,
      minzoom: 8,
      layout: {
        visibility: overlayState.favourites ? 'visible' : 'none',
        'text-field': ['get', 'name'],
        'text-font': overlayTextFont,
        'text-size': 11,
        'text-allow-overlap': false,
        'text-offset': [0, 1.1],
        'text-anchor': 'top',
        'text-padding': 4,
      },
      paint: {
        'text-color': MARKER_FAVOURITE_COLOUR,
        'text-halo-color': 'rgba(255,255,255,0.95)',
        'text-halo-width': 1.4,
      },
    });
    raiseMarkerLayers();
    // SNOW-658 review: the pins are on the map (or explicitly hidden) only
    // as of this line, and every path that gets them there ends here — the
    // boot restore, the lazy load, the user's very first saved favourite,
    // and the re-install after a basemap swap. Announcing from the one
    // install function covers all four; announcing from each caller is how
    // one of them would eventually be forgotten and leave a stale ring.
    announceOverlayVisibility();
    // Rule 8: a re-installed layer is drawn at full strength; an open
    // pin is lit again.
    if (openPlaceSheet) paintPointSelection();
  };

  // The route line's two colours, named once. MapLibre paint properties
  // cannot reference a CSS `@theme` token at all, so these mirror
  // --color-route-line and --color-route-line-casing in src/css/main.css and
  // are kept in step with them by hand — the idiom installFavouritesLayer
  // uses for its star colour. They are constants rather than four literals
  // because the end markers are painted from the same two values: a start
  // dot in a different fuchsia from its own line would be a bug nobody
  // would think to look for.
  const ROUTE_LINE_COLOUR = '#c026d3';
  const ROUTE_CASING_COLOUR = '#1a1916';
  // SNOW-1019: the route cursor's ink on the map. The cursor dot takes
  // the route line's own fuchsia with a white ring (mirroring
  // --color-card, the surface the rails are drawn on), so it reads over
  // both leg colours and over any basemap. SNOW-1052 removed the
  // highlighted stretch a rail selection used to draw, and its two inks.
  const ROUTE_CURSOR_HALO = '#ffffff';

  // SNOW-1019 took the fall-line arrows off the map (the bank ribbon that
  // replaced them went with rail two, SNOW-1065). The server still sends
  // `fall_lines` on the slope record; nothing here draws them.

  // The zoom from which a route's core is painted in the slope classes
  // rather than its leg colours (legs-not-slope-classes-on-the-map.md,
  // 2026-09-30). The leg lines stop here and the class lines start. Owned
  // by the shared route drawing since SNOW-1212, so the trip page and the
  // meeting picker switch at the same zoom; read at parse time, which is
  // why map.html loads that core ahead of the bundle.
  const ROUTE_SLOPE_MINZOOM = self.pwaRouteDrawingCore.ROUTE_SLOPE_MINZOOM;

  // The deepest zoom at which a tap selects a region. The inverse of the
  // route slope classes (z14) and the terrain filter (z12), which only
  // start as you zoom in: a region is a whole valley's worth of ground, so
  // past z10 it no longer fits the screen and a tap that selected it would
  // name a selection the reader cannot see — typically a tap just off a
  // route they meant to open. Above it the fill still draws, and a tap on
  // it reads as a tap on empty map.
  const REGION_SELECT_MAXZOOM = 10;

  /**
   * The zoom gates the staff "Tune the overlays" panel has moved, by
   * window.pwaZoomGates key (map_layer_tuning.js, through
   * `window.pwaZoomGates.tune`). Empty for every other reader, so each gate
   * is its constant.
   *
   * @type {Map<string, number>}
   */
  const zoomGateOverrides = new Map();

  /**
   * A gate's zoom: the tuned one, or the map's own.
   *
   * @param {string} key A window.pwaZoomGates key.
   * @param {number} fallback The map's own zoom for it.
   * @returns {number}
   */
  const gateZoom = (key, fallback) => (zoomGateOverrides.has(key) ? /** @type {number} */ (zoomGateOverrides.get(key)) : fallback);

  /**
   * Whether a tap on the region fill selects the region at this zoom.
   *
   * Judged on the WHOLE zoom, the number the zoom roundel's face shows, so
   * the control and the tap agree: a camera at 10.6 reads "10" and still
   * selects.
   *
   * @param {number} zoom The map's camera zoom.
   * @returns {boolean} True at REGION_SELECT_MAXZOOM or below.
   */
  const regionsSelectableAt = (zoom) => Math.floor(zoom) <= gateZoom('region_select', REGION_SELECT_MAXZOOM);

  /**
   * The slope-class segments for a routes payload, each tagged with its
   * leg. Guarded like the legs, and for the same reason: a missing core
   * costs the classes, not the routes overlay.
   *
   * Records how many segments it produced in `routeSlopeSegmentCount`.
   * Every write to the `routes-slopes` source goes through here, so the
   * count is what that source draws. The zoom control's `route_slopes`
   * gate reads it: a route that is unsampled, or has no usable heights,
   * yields no segments and keeps its leg colours past z14, so it must not
   * put a tick on the scale.
   *
   * @param {?object} geojson The routes FeatureCollection.
   * @returns {{type: string, features: Array<object>}} A line
   *   FeatureCollection, empty when nothing has been sampled.
   */
  let routeSlopeSegmentCount = 0;
  const routeSlopesFor = (geojson) => {
    const core = self.pwaRouteLegsCore;
    const collection = core && core.slopeSegmentCollection
      ? core.slopeSegmentCollection(geojson)
      : { type: 'FeatureCollection', features: [] };
    routeSlopeSegmentCount = collection.features.length;
    return collection;
  };

  /**
   * The start/finish point features for a routes payload.
   *
   * A guarded wrapper over the core: `route_markers_core.js` is a separate
   * classic script, and every other core on this map is read defensively
   * for the same reason — a load failure should cost the markers, not the
   * whole routes overlay.
   *
   * The endpoints layer is deliberately NOT in MARKER_EXCLUSION_LAYERS. A
   * tap on a marker should open the route it belongs to, and it already
   * does: the marker sits on the line's own endpoint, well inside the 8px
   * tolerance markerUnderPoint gives `routes-line`. Adding it to the
   * exclusion set would mean maintaining a second path to the same popup.
   *
   * @param {?object} geojson The routes FeatureCollection.
   * @returns {{type: string, features: Array<object>}} A point
   *   FeatureCollection, empty when the core is unavailable.
   */
  const routeEndpointsFor = (geojson) => {
    const core = self.pwaRouteMarkersCore;
    if (!core) return { type: 'FeatureCollection', features: [] };
    return core.endpointsGeojson(geojson);
  };

  /**
   * The leg lines for a routes payload (SNOW-1017).
   *
   * A guarded wrapper over `route_legs_core.js`, on the same terms as
   * `routeEndpointsFor` above: a load failure should cost the legs, not
   * the routes overlay. An empty collection is what the fallback has to
   * be — `setData` throws on a null — and it paints nothing, which leaves
   * every route drawn by `routes-line` (route_drawing_core.js's
   * `flatFilter`).
   *
   * @param {?object} geojson The routes FeatureCollection.
   * @returns {{type: string, features: Array<object>}} A line
   *   FeatureCollection, empty when the core is unavailable.
   */
  const routeLegsFor = (geojson) => {
    const core = self.pwaRouteLegsCore;
    if (!core) return { type: 'FeatureCollection', features: [] };
    return core.legCollection(geojson);
  };

  /**
   * The lift rides and their stations for a routes payload (SNOW-994).
   *
   * Guarded like the legs, for the same reason: a load failure of
   * `route_lifts_core.js` costs the lift line, not the routes overlay.
   *
   * @param {?object} geojson The routes FeatureCollection.
   * @returns {{type: string, features: Array<object>}} Lines and points,
   *   empty when no route rode a lift.
   */
  const routeLiftsFor = (geojson) => {
    const core = self.pwaRouteLiftsCore;
    if (!core) return { type: 'FeatureCollection', features: [] };
    return core.liftCollection(geojson);
  };

  /**
   * The numbered transition markers for a routes payload (SNOW-1017).
   *
   * Guarded like the legs above, and for the same reason.
   *
   * @param {?object} geojson The routes FeatureCollection.
   * @returns {{type: string, features: Array<object>}} A Point
   *   FeatureCollection, empty when there is nothing to mark.
   */
  const routeTransitionsFor = (geojson) => {
    const core = self.pwaRouteLegsCore;
    if (!core) return { type: 'FeatureCollection', features: [] };
    return core.transitionCollection(geojson);
  };

  /**
   * Show the legend card's route-legs key while it applies (SNOW-1017,
   * replacing SNOW-910's route-steepness key).
   *
   * TWO conditions, and both are needed. The overlay has to be drawn — a
   * key for something not on screen is clutter on every other visit, which
   * is `syncCoverageLegend`'s reasoning above — AND the reader has a route
   * on it. Most readers have no routes at all, and every one of them would
   * otherwise get a key explaining a line they have never uploaded. Which
   * of its rows show (legs, the flat line, slope colours, marks) follows
   * the view, in map_legend.js.
   *
   * Reads live layer state rather than a flag of its own, which is what
   * makes it correct however the caller reached here: boot, a toggle, a
   * basemap swap, or an upload landing. Bound to
   * `snowdesk:overlay-visibility-changed` for the first three and called
   * directly for the last.
   *
   * `hidden` rather than a class, matching the sections it sits beside. A
   * missing element is not an error — this partial is embedded on pages
   * that carry no legend.
   *
   * @returns {void}
   */
  const syncRouteLegLegend = () => {
    const section = document.getElementById('map-route-legs-section');
    if (!section) return;
    // Any route, legged or not: the key has a row for the flat line a
    // route is drawn as before its legs, and the legend keeps to the rows
    // in view (map_legend.js, 3 Nov 2026).
    // SNOW-1731: it keys the SELECTED line, a saved route or a trip, so
    // it stands while any line is drawn, or a trip's own line is open.
    const features = (routesGeojsonCache && routesGeojsonCache.features) || [];
    const trips = (tripLinesCache && tripLinesCache.features) || [];
    const anyLine = features.length > 0 || trips.length > 0;
    section.hidden = !((layerPainted('routes-line') && anyLine) || !!tripRouteGeojsonCache);
  };

  document.addEventListener(
    'snowdesk:overlay-visibility-changed', syncRouteLegLegend,
  );

  // ---- SNOW-1731: every line on one map ----
  //
  // The reader's trips draw at rest beside their routes, from
  // /trips/lines.geojson: Recorded solid green, Planned dashed blue, a
  // recorded day's lift rides thin and dashed (route_drawing_core.js
  // `kindLineLayers`). They sit over the routes' flat line and under the
  // selected route's legs, so the order from the bottom is Other, Planned,
  // Recorded. map_lines_core.js decides each layer's filter: a line at rest
  // is flat, and only the selected one draws its detail.
  //
  // SNOW-1742: two switches draw them. Routes draws the planned line and
  // its casing, whatever the day; Your season (a tick in Conditions) draws
  // the recorded line, its casing and its lift rides, of the date row's
  // day alone (`syncRecordedDay`). The lines are read and installed when
  // either is on, and neither switch ever writes the other's preference
  // (docs/decisions/recorded-days-show-on-their-own-day.md).
  const TRIP_LINES_SOURCE = 'trip-lines';
  // The feed's last payload, for a basemap swap's re-install and the key.
  let tripLinesCache = null;
  // The trip-lines layers as installed, with their own filters and paint.
  let tripLineLayerDefs = [];
  // Bumped by every read, so only the latest one lands.
  let tripLinesGeneration = 0;
  // SNOW-1742: the latest read's promise, which a superseded first read
  // waits on (`ensureTripLinesRead`).
  let tripLinesLatestRead = null;
  // SNOW-1742: the first read, shared by Routes and Your season, so the
  // two loading together read the feed once. Cleared when it held nothing.
  let tripLinesFirstRead = null;
  // SNOW-1742: whether `currentDisplayedDate` (declared far below) has been
  // initialised. The key is synced on every visibility announcement, and
  // the boot announces before that line has run: reading it then is a
  // temporal-dead-zone throw. No day is known until it is.
  let displayedDateDeclared = false;

  /**
   * Add the trip lines' source and layers, over the routes' flat line.
   *
   * Called by installRoutesLayer and, SNOW-1742, by Your season's load,
   * whichever comes first, and again after a basemap swap; idempotent on
   * the source. Installed before the routes, the layers are moved under
   * the selected route's legs once the routes land, so the paint order is
   * the same whichever overlay installed them. Each pair starts drawn as
   * its own switch says, and the recorded layers are filtered to the day
   * at once (`syncRecordedDay`), so no other day's recording is drawn.
   *
   * @returns {void}
   */
  const installTripLines = () => {
    const drawing = self.pwaRouteDrawingCore;
    const lines = self.pwaMapLinesCore;
    if (!drawing || !lines || typeof drawing.kindLineLayers !== 'function') return;
    // Under the selected route's legs, over every route's flat line.
    const before = map.getLayer('routes-leg-casing') ? 'routes-leg-casing' : undefined;
    if (map.getSource(TRIP_LINES_SOURCE)) {
      if (before) {
        for (const layer of tripLineLayerDefs) {
          if (map.getLayer(layer.id)) map.moveLayer(layer.id, before);
        }
      }
      return;
    }
    map.addSource(TRIP_LINES_SOURCE, {
      type: 'geojson',
      data: lines.tripLinesData(tripLinesCache),
    });
    const defs = drawing.kindLineLayers({
      prefix: TRIP_LINES_SOURCE,
      source: TRIP_LINES_SOURCE,
      plannedVisible: overlayDrawn('routes'),
      recordedVisible: overlayDrawn('your_season'),
    });
    for (const layer of defs) map.addLayer(layer, before);
    tripLineLayerDefs = defs.map((layer) => ({
      id: layer.id, type: layer.type, filter: layer.filter, paint: { ...(layer.paint || {}) },
    }));
    syncRecordedDay();
    // SNOW-1742: Your season installs these with Routes off, so no routes'
    // install paints the selection after them: a sheet already open fades
    // every other line here (design rule 8).
    paintRouteSelection();
  };

  /**
   * Read every trip's line and draw it, or the copy kept offline.
   *
   * Write-through to the offline overlay cache, principal-scoped as the
   * routes are, so the lines draw offline; a trip's sheet opens offline
   * only where its own route.geojson is held.
   *
   * @returns {Promise<boolean>} Whether a payload was applied.
   */
  const loadTripLines = () => {
    const read = readTripLines();
    tripLinesLatestRead = read;
    return read;
  };

  /**
   * One read of the trip lines, for `loadTripLines`, which keeps the latest.
   *
   * @returns {Promise<boolean>} Whether a payload was applied.
   */
  const readTripLines = async () => {
    if (!TRIP_LINES_URL) return false;
    const generation = ++tripLinesGeneration;
    let data = await fetch(TRIP_LINES_URL, { credentials: 'same-origin' })
      .then((r) => (r.ok ? r.json() : null))
      .catch(() => null);
    if (data && Array.isArray(data.features)) {
      window.pwaMapOverlayCache?.putOverlay('trip_lines', data);
    } else {
      data = (await window.pwaMapOverlayCache?.getOverlay('trip_lines')) || null;
    }
    if (!data || generation !== tripLinesGeneration) return false;
    tripLinesCache = data;
    const lines = self.pwaMapLinesCore;
    if (lines) map.getSource(TRIP_LINES_SOURCE)?.setData(lines.tripLinesData(data));
    syncRecordedDay();
    syncRouteLegLegend();
    return true;
  };

  /**
   * Whether a payload is held once `read` settles: when a later read
   * superseded it before anything was held, the answer is the latest
   * read's, so an overlay waiting on the first read still installs.
   *
   * @param {Promise<boolean>} read
   * @returns {Promise<boolean>}
   */
  const tripLinesHeldAfter = async (read) => {
    const applied = await read;
    if (applied || tripLinesCache) return true;
    const latest = tripLinesLatestRead;
    return latest && latest !== read ? tripLinesHeldAfter(latest) : false;
  };

  /**
   * The trip lines' first read, shared by whichever overlay asks first
   * (SNOW-1742). Resolves to whether a payload is held, waiting on a later
   * read that superseded it; a read that held nothing is forgotten, so the
   * next ask tries again.
   *
   * @returns {Promise<boolean>}
   */
  const ensureTripLinesRead = () => {
    if (!tripLinesFirstRead) {
      tripLinesFirstRead = tripLinesHeldAfter(loadTripLines()).then((held) => {
        if (!held) tripLinesFirstRead = null;
        return held;
      });
    }
    return tripLinesFirstRead;
  };

  /**
   * The day whose recordings draw (SNOW-1742): the date row's, while
   * Conditions is on and Your season is ticked; null otherwise
   * (map_lines_core.js `recordedDay`).
   *
   * @returns {?string}
   */
  const recordedDayNow = () => {
    const lines = self.pwaMapLinesCore;
    if (!lines || typeof lines.recordedDay !== 'function') return null;
    return lines.recordedDay({
      dated: !modeSuppressed('your_season'),
      enabled: !!overlayState.your_season,
      date: displayedDateDeclared ? currentDisplayedDate : null,
    });
  };

  /**
   * Draw the day's recordings and name them in the key (SNOW-1742).
   *
   * Re-applies every line filter (`applyLineFilters`, which filters the
   * recorded layers to `recordedDayNow`) and the key in one go. Runs on a
   * day change, a mode change, the row's toggle, once the lines are read
   * and once they are installed. Each call replaces the filters, so no
   * part of an earlier day's recording, casing or lift ride stays drawn.
   * An open recording's own `trip-route-*` layers are not filtered, so it
   * stays drawn until its sheet closes.
   *
   * @returns {void}
   */
  const syncRecordedDay = () => {
    applyLineFilters();
    syncLineKey();
  };

  /**
   * Format a number in the page's language.
   *
   * @param {number} value
   * @param {number} digits Fraction digits, exactly.
   * @returns {string}
   */
  const formatFigure = (value, digits) => {
    const lang = document.documentElement.lang || undefined;
    return new Intl.NumberFormat(lang, {
      minimumFractionDigits: digits, maximumFractionDigits: digits,
    }).format(value);
  };

  /**
   * Show the map's line key while a line is drawn, and each of its items
   * while a line of that kind is (public/partials/_map_line_key.html).
   *
   * SNOW-1742: Planned and Other show while Routes is drawn; the Your
   * season item shows on the day's recordings alone, with their figures
   * ("Your season · Sun 21 Dec · 22.8 km · 2,322 m ↓"), Routes on or off.
   *
   * @returns {void}
   */
  const syncLineKey = () => {
    const key = document.getElementById('map-line-key');
    const lines = self.pwaMapLinesCore;
    if (!key || !lines) return;
    const day = recordedDayNow();
    const kinds = lines.kindsDrawn(routesGeojsonCache, tripLinesCache, day);
    const figures = map.getSource(TRIP_LINES_SOURCE)
      ? lines.recordedDayFigures(tripLinesCache, day)
      : null;
    const routesDrawn = layerPainted('routes-line');
    let any = false;
    key.querySelectorAll('[data-line-key-item]').forEach((item) => {
      const kind = item.getAttribute('data-line-key-item');
      const on = kind === 'season' ? !!figures : routesDrawn && !!kinds[kind];
      item.hidden = !on;
      any = any || on;
    });
    const season = key.querySelector('[data-line-key-season]');
    if (season) season.textContent = figures ? seasonFigures(figures) : '';
    key.hidden = !any;
  };

  /**
   * The Your season item's words for a day's figures, from the key's
   * strings template: one message with the day (as the date row writes
   * it, map_shared.js `formatDateWeekday`), the length and the descent,
   * or its twin without the descent when that is unknown. The same two
   * messages the key's previews render. Each figure is kept whole
   * (map_lines_core.js `keepFiguresWhole`), so it wraps only between them.
   *
   * @param {{date: string, distance_m: number, descent_m: ?number}} figures
   * @returns {string}
   */
  const seasonFigures = (figures) => {
    const strings = self.pwaStrings;
    const words = self.pwaStrings.read('map-line-key-strings-template', {
      season: 'Your season · %(day)s · %(km)s km · %(m)s m ↓',
      'season-no-descent': 'Your season · %(day)s · %(km)s km',
    });
    const hasDescent = typeof figures.descent_m === 'number';
    const line = strings.interpolate(
      hasDescent ? words.season : words['season-no-descent'],
      {
        day: formatDateWeekday(figures.date, readTodayDateParam()),
        km: formatFigure(figures.distance_m / 1000, 1),
        m: hasDescent ? formatFigure(figures.descent_m, 0) : '',
      },
    );
    const core = self.pwaMapLinesCore;
    return core && core.keepFiguresWhole ? core.keepFiguresWhole(line) : line;
  };

  document.addEventListener('snowdesk:overlay-visibility-changed', syncLineKey);

  /**
   * The payload the `routes` source is given (SNOW-1017).
   *
   * The server's payload with `legs` removed from every route whose legs
   * the core cannot slice (route_legs_core.js's `withDrawableLegs`), so the
   * flat-line filter's `has legs` test is true only of a route the leg
   * layers actually draw. `routesGeojsonCache` keeps the server's payload
   * untouched — the rail reads its legs from there, and the rail's legs are
   * in sample indices, which an old payload has.
   *
   * With no core the payload passes through as it is, and the filter is
   * null, so the flat line draws every route.
   *
   * @param {?object} geojson The routes FeatureCollection.
   * @returns {?object} The payload for the `routes` source.
   */
  // SNOW-1262: routes drawn offline and still waiting in the mutation
  // queue, as plain LineStrings flagged `queued`. Merged into the routes
  // source (routesSourceData), never into routesGeojsonCache or the offline
  // cache: the server has not got them, and the next routes:geojson read
  // replaces whatever the cache holds. Filled by refreshQueuedRoutes.
  let queuedRouteFeatures = [];

  const routesSourceData = (geojson) => {
    const core = self.pwaRouteLegsCore;
    // SNOW-1262: a queued route has no legs and no slope record, so the
    // shared drawing draws it as the flat line — the plain line the user
    // drew, until the replay lands and the feed's own copy replaces it.
    const merged = queuedRouteFeatures.length
      ? { ...geojson, features: [...(geojson.features || []), ...queuedRouteFeatures] }
      : geojson;
    return core && core.withDrawableLegs ? core.withDrawableLegs(merged) : merged;
  };

  // ---- One route selected (Hugo, 2026-11-26) ----
  //
  // Selecting a route lights it and dims every other route, the GPX
  // Explorer's rule (route_drawing_core.js `selectionPaint`). A tap no
  // longer zooms to it: the camera stays where the reader put it, and
  // Zoom to route, in the panel's "…" menu, is the way in.
  //
  // The routes overlay's layer definitions, kept at install so the
  // opacity a close puts back is the drawing's own.
  let routeLayerDefs = [];
  // What the route panel has open: null, `{uuid}`, `{token}` (a pending
  // share), or `{}` for a trip's or a tour's line, which dims every saved
  // route.
  let selectedRoute = null;

  /**
   * Light the selected route and dim the rest, or put every route back.
   *
   * Called when a route is selected, when the panel closes and when the
   * layers are installed again (a basemap swap drops them).
   *
   * @returns {void}
   */
  const paintRouteSelection = () => {
    applyLineFilters();
    // SNOW-1731: a hidden route's marks show while it is the one selected.
    if (routeRiskClasses.size) {
      map?.getSource(ROUTE_RISK_SOURCE_ID)?.setData(routeRiskFor(routesGeojsonCache));
    }
    const drawing = self.pwaRouteDrawingCore;
    if (!map || !drawing || typeof drawing.selectionPaint !== 'function') return;
    if (typeof map.setPaintProperty !== 'function') return;
    for (const [id, property, value] of drawing.selectionPaint(routeLayerDefs, selectedRoute)) {
      if (map.getLayer(id)) map.setPaintProperty(id, property, value);
    }
    // SNOW-1731: every line is one kind of object, so a trip's line at rest
    // fades with the routes while any line is selected (design rule 8).
    // The selected trip's own line is filtered out of these layers.
    for (const [id, property, value] of drawing.selectionPaint(
      tripLineLayerDefs, selectedRoute ? {} : null,
    )) {
      if (map.getLayer(id)) map.setPaintProperty(id, property, value);
    }
  };

  /**
   * Filter every line layer for the selection (SNOW-1731): a line at rest
   * is flat, the selected route alone draws its legs, slope classes and
   * marks, a route a Planned trip was planned from stays off at rest, and
   * the selected trip's line at rest gives way to its own layers.
   *
   * SNOW-1742: and a recording at rest draws on its own day alone
   * (`recordedDayNow`).
   *
   * @returns {void}
   */
  const applyLineFilters = () => {
    const lines = self.pwaMapLinesCore;
    if (!map || !lines || typeof map.setFilter !== 'function') return;
    for (const [id, filter] of lines.routeFilters(routeLayerDefs, 'routes', selectedRoute)) {
      if (map.getLayer(id)) map.setFilter(id, filter);
    }
    const tripUuid = openTrip && openTrip.uuid ? openTrip.uuid : null;
    const day = recordedDayNow();
    for (const [id, filter] of lines.tripLineFilters(tripLineLayerDefs, tripUuid, day)) {
      if (map.getLayer(id)) map.setFilter(id, filter);
    }
  };

  /**
   * Record which route the panel opened on, and paint it.
   *
   * @param {{uuid?: ?string, token?: ?string, trip?: boolean, tour?: boolean}} identity
   *   As bindRouteCursor takes it.
   * @returns {void}
   */
  const selectRoute = (identity) => {
    const other = identity.trip === true || identity.tour === true;
    if (!other && identity.uuid) selectedRoute = { uuid: identity.uuid };
    else if (!other && identity.token) selectedRoute = { token: identity.token };
    else selectedRoute = {};
    paintRouteSelection();
  };

  // SNOW-1741: while Edit recording is open its own legs are the lines to
  // read, so every saved route and trip line, the edited one included,
  // fades to SELECTION_FADE (design rule 8); closing it paints the
  // selection the panel had again.
  let selectionBeforeRecordingEdit;
  // An open trip or tour draws under its own layers (`trip-route-*`,
  // `ski-tour-route-*`), which no selection paints: their own paint is
  // read when the panel opens, faded while it is open and put back on
  // close.
  const OPEN_LINE_PREFIXES = ['trip-route-', 'ski-tour-route-'];
  let openLineDefsBeforeRecordingEdit = null;

  /**
   * The open trip's and tour's layers as drawn now, with their own paint.
   *
   * @returns {Array<{id: string, type: string, paint: object}>}
   */
  const openLineLayerDefs = () => {
    if (!map || typeof map.getStyle !== 'function') return [];
    const style = map.getStyle();
    return ((style && style.layers) || [])
      .filter((layer) => OPEN_LINE_PREFIXES.some((prefix) => layer.id.startsWith(prefix)))
      .map((layer) => ({ id: layer.id, type: layer.type, paint: { ...(layer.paint || {}) } }));
  };

  /**
   * Fade the open trip's and tour's own layers, or put their paint back.
   *
   * @param {boolean} active Whether Edit recording is open.
   * @returns {void}
   */
  const paintOpenLinesForRecordingEdit = (active) => {
    const drawing = self.pwaRouteDrawingCore;
    if (!map || !drawing || typeof map.setPaintProperty !== 'function') return;
    if (active && openLineDefsBeforeRecordingEdit === null) {
      openLineDefsBeforeRecordingEdit = openLineLayerDefs();
    }
    const defs = openLineDefsBeforeRecordingEdit || [];
    const selection = active ? { key: 'uuid', value: '' } : null;
    for (const [id, property, value] of drawing.selectionPaint(defs, selection)) {
      if (map.getLayer(id)) map.setPaintProperty(id, property, value);
    }
    if (!active) openLineDefsBeforeRecordingEdit = null;
  };

  document.addEventListener('snowdesk:recording-edit-changed', (event) => {
    const active = !!(event.detail && event.detail.active);
    if (active) {
      if (selectionBeforeRecordingEdit === undefined) selectionBeforeRecordingEdit = selectedRoute;
      selectedRoute = { key: 'uuid', value: '' };
    } else if (selectionBeforeRecordingEdit !== undefined) {
      selectedRoute = selectionBeforeRecordingEdit;
      selectionBeforeRecordingEdit = undefined;
    }
    paintRouteSelection();
    paintOpenLinesForRecordingEdit(active);
  });

  // The panel closing — its ×, Escape, a tap on the map — puts every
  // route back.
  document.addEventListener('snowdesk:route-rail-changed', () => {
    if (!selectedRoute || (window.pwaRouteRail && window.pwaRouteRail.isOpen())) return;
    selectedRoute = null;
    paintRouteSelection();
  });

  // Removes the map's subscription to the open route's cursor.
  let unsubscribeRouteCursor = null;
  // SNOW-1579: what the panel was last opened on, as bindRouteCursor was
  // handed it — a route's uuid or token, or the trip or tour slot — or null.
  let boundRouteIdentity = null;
  // SNOW-1019: the open route the map follows the cursor of — its uuid,
  // the cursor, its parsed slope record, legs and lift rides, its geometry's
  // coordinates (SNOW-1053: the segments' paths follow them), and each
  // segment's middle in [lon, lat] — or null. Read by the tap, which
  // converts a pointer on the line into a sample index.
  let routeCursorTarget = null;

  /**
   * Let go of a stop the route profile's pause mark selected (SNOW-1537),
   * before the map places an ordinary point: the cursor tells nobody when
   * the point lands on the stop's own segment, so the point header would
   * keep the stop card.
   */
  const releaseRouteStop = () => {
    const card = window.pwaRoutePointCard;
    if (card && typeof card.selectStop === 'function') card.selectStop(null);
  };
  // SNOW-1019: what the cursor's source holds — the cursor dot — as a
  // FeatureCollection. Module state because a basemap re-install rebuilds
  // the source from scratch and has to repaint the current index under an
  // open rail.
  const EMPTY_ROUTE_CURSOR_FC = Object.freeze({ type: 'FeatureCollection', features: [] });
  let routeCursorPointData = EMPTY_ROUTE_CURSOR_FC;
  // SNOW-1019: keeping the cursor's dot out from under the route panel. True
  // while THIS module writes the index (a tap on the line), so
  // follow() does not pan the map under the pointer that wrote it; true
  // while a pan is in flight, so taps in quick succession make one pan and
  // not a queue; true while the reader drags the map, which a pan would
  // fight; and whether an index arrived during a pan, so the dot is
  // checked once more when it lands.
  let mapWritesRouteIndex = false;
  let routeCursorPanInFlight = false;
  let routeCursorPanPending = false;
  let mapDragging = false;
  let lastRouteCursorIndex = null;

  /**
   * Parse a feature property the routes cache may hold JSON-encoded.
   *
   * @param {*} value A raw property value.
   * @returns {*} The parsed value, or null if it could not be read.
   */
  const parseRouteProperty = (value) => {
    if (typeof value !== 'string') return value == null ? null : value;
    try {
      return JSON.parse(value);
    } catch (_err) {
      return null;
    }
  };

  /**
   * The dot for one cursor index on the open route, or null.
   *
   * From the slope record where the route has one (in its segment's
   * class colour); otherwise from the share midpoint `bindRouteCursor`
   * placed for a route never sampled, with no `colour`, so the layer
   * falls back to the route's own (2026-10-02).
   *
   * @param {?number} index The cursor's index.
   * @returns {?object} A Point Feature, or null.
   */
  const routeCursorFeature = (index) => {
    const core = self.pwaRouteCursorMapCore;
    if (!core || !routeCursorTarget || index === null || index === undefined) return null;
    const point = core.cursorPoint(
      routeCursorTarget.slope,
      index,
      routeCursorTarget.coordinates,
      routeCursorTarget.lifts,
    );
    if (point || core.sampleCount(routeCursorTarget.slope)) return point;
    const middle = routeCursorTarget.midpoints[index];
    if (!middle) return null;
    return {
      type: 'Feature',
      geometry: { type: 'Point', coordinates: middle },
      properties: { index: index },
    };
  };

  /**
   * The cursor's segment on the open route as a line, or null (SNOW-1145).
   *
   * Only a route with a slope record has segments; one never sampled
   * answers null and keeps its dot.
   *
   * @param {?number} index The cursor's index.
   * @returns {?object} A LineString Feature, or null.
   */
  const routeCursorSegment = (index) => {
    const core = self.pwaRouteCursorMapCore;
    if (!core || typeof core.cursorSegment !== 'function' || !routeCursorTarget) return null;
    if (index === null || index === undefined) return null;
    return core.cursorSegment(
      routeCursorTarget.slope,
      index,
      routeCursorTarget.coordinates,
      routeCursorTarget.lifts,
    );
  };

  /**
   * Put the cursor's index on the map (SNOW-1019).
   *
   * Writes it into module state first, so a source installed later — a
   * basemap re-install — starts from it, then into the source if it is
   * there. The source holds the dot and, on a sampled route, the
   * segment the dot stands for (SNOW-1145), which the map draws in the
   * dot's place from ROUTE_SLOPE_MINZOOM.
   *
   * @param {?{index: ?number}} state The cursor's state, or null to clear
   *   the dot.
   * @returns {void}
   */
  const paintRouteCursor = (state) => {
    const point = state ? routeCursorFeature(state.index) : null;
    const segment = point ? routeCursorSegment(state.index) : null;
    // SNOW-1145: a dot with a segment to stand for hides from z14, where
    // the segment is drawn in its place; one without (a route never
    // sampled) stays a ring at every zoom.
    if (point && segment) point.properties.segment = true;
    routeCursorPointData = point
      ? { type: 'FeatureCollection', features: segment ? [point, segment] : [point] }
      : EMPTY_ROUTE_CURSOR_FC;
    for (const id of [ROUTE_CURSOR_SOURCE, TRIP_ROUTE_CURSOR_SOURCE, TOUR_ROUTE_CURSOR_SOURCE]) {
      const pointSource = map.getSource(id);
      if (pointSource) pointSource.setData(routeCursorDataFor(id));
    }
  };

  /**
   * What one cursor source should hold: the point, if it belongs to the
   * route this source draws, and nothing otherwise.
   *
   * The trip's cursor layers are always visible (it has no overlay switch),
   * so a saved route's point written there too would stay on the map after
   * the routes overlay is switched off.
   *
   * @param {string} sourceId ROUTE_CURSOR_SOURCE, TRIP_ROUTE_CURSOR_SOURCE
   *   or TOUR_ROUTE_CURSOR_SOURCE.
   * @returns {Object} A FeatureCollection.
   */
  const routeCursorDataFor = (sourceId) => {
    let active = ROUTE_CURSOR_SOURCE;
    if (routeCursorTarget && routeCursorTarget.trip) active = TRIP_ROUTE_CURSOR_SOURCE;
    if (routeCursorTarget && routeCursorTarget.tour) active = TOUR_ROUTE_CURSOR_SOURCE;
    return sourceId === active ? routeCursorPointData : EMPTY_ROUTE_CURSOR_FC;
  };

  /**
   * Follow the open route's cursor (SNOW-1017, widened by SNOW-1019).
   *
   * The ONE subscription the map holds to the route cursor: the cursor
   * index is drawn as a dot on the line. The map writes back too — the
   * tap below converts a pointer on the open route's line into an index —
   * through the `routeCursorTarget` this sets.
   *
   * Called after every `pwaRouteRail.open`. Drops the previous route's
   * subscription first — the rail made a new cursor for this route and the
   * old one will never speak again. With no cursor (a route too short to
   * hold a segment) or no identity, there is nothing to follow: the cursor
   * marks are cleared.
   *
   * A route is identified by its uuid, or by its share token when it is a
   * pending share, which a non-owner is never handed a uuid for
   * (2026-10-02): its panel has a cursor like any other, so a tap on its
   * line places the point too.
   *
   * A route never sampled has no slope record to place segments by; its
   * midpoints are equal shares of the line instead, over the same count
   * the panel sizes its cursor from (the legs' extent), so a tap still
   * lands on an index and the dot is still drawn.
   *
   * The rail's `close()` clears the index before it lets the cursor go
   * (route_rail.js), so a close from the rail's own ×, Escape or backdrop
   * reaches here as an empty state and clears the dot.
   *
   * The subscription itself is dropped LAZILY, on the next open, not on
   * the close. That costs nothing: the rail drops a closed cursor and
   * never touches it again, so it emits nothing more, and the listener
   * left on it is inert until this function replaces it.
   *
   * SNOW-1278: a SAC tour opened from "Find a route" is identified as
   * `{tour: true}`, like a trip: it is the one tour the map is drawing.
   * Binding anything else stops drawing that tour.
   *
   * SNOW-1579: the identity is kept (`boundRouteIdentity`), so the trip a
   * reader viewed on the map can tell when another route has taken its
   * place in the panel (`tripStillSelected`).
   *
   * @param {{uuid?: ?string, token?: ?string, trip?: boolean, tour?: boolean}} identity
   *   The opened route's uuid, a pending share's token, or the trip or tour
   *   slot.
   * @returns {void}
   */
  const bindRouteCursor = (identity) => {
    boundRouteIdentity = identity;
    if (unsubscribeRouteCursor) unsubscribeRouteCursor();
    unsubscribeRouteCursor = null;
    selectRoute(identity);
    routeCursorTarget = null;
    const cursor = window.pwaRouteRail?.cursor ? window.pwaRouteRail.cursor() : null;
    const trip = identity.trip === true;
    const tour = !trip && identity.tour === true;
    if (!tour) clearTourRoute();
    const uuid = trip || tour ? null : identity.uuid || null;
    const token = trip || tour || uuid ? null : identity.token || null;
    if (cursor && (trip || tour || uuid || token)) {
      // SNOW-1213: a trip's route is not in the routes overlay; it is the
      // one feature a trip arrival drew. A tour is the same (SNOW-1278).
      const feature = trip ? tripRouteFeature() : tour ? tourRouteFeature : (
        (routesGeojsonCache && routesGeojsonCache.features) || []
      ).find(
        (f) => f && f.properties
          && (uuid ? f.properties.uuid === uuid : f.properties.token === token),
      );
      const props = (feature && feature.properties) || {};
      const slope = parseRouteProperty(props.slope);
      const legs = parseRouteProperty(props.legs);
      const core = self.pwaRouteCursorMapCore;
      // SNOW-1053: the line the slope segments are drawn along, so the dot
      // sits on the same path rather than on a chord across a bend.
      const geometry = feature && feature.geometry;
      const coordinates = geometry && Array.isArray(geometry.coordinates)
        ? geometry.coordinates
        : [];
      const legList = Array.isArray(legs) ? legs : [];
      const lastLeg = legList.length ? legList[legList.length - 1] : null;
      let midpoints = [];
      if (core && core.sampleCount(slope)) {
        midpoints = core.segmentMidpoints(slope, coordinates);
      } else if (core && lastLeg && Number.isInteger(lastLeg.to)) {
        // The count route_rail.js sizes the cursor from, for the same route.
        // SNOW-1732: shares of the kept length, none landing in a gap.
        const breaks = parseRouteProperty(props.breaks);
        midpoints = core.shareMidpoints(coordinates, lastLeg.to + 1, Array.isArray(breaks) ? breaks : []);
      }
      routeCursorTarget = {
        uuid: uuid,
        token: token,
        trip: trip,
        tour: tour,
        cursor: cursor,
        slope: slope,
        legs: legList,
        // The lift rides: the cursor on one is teal, not a slope class.
        lifts: self.pwaRouteLiftsCore
          ? self.pwaRouteLiftsCore.ranges({ lift_ranges: parseRouteProperty(props.lift_ranges) })
          : [],
        coordinates: coordinates,
        midpoints: midpoints,
      };
      lastRouteCursorIndex = cursor.state().index;
      const follow = (state) => {
        paintRouteCursor(state);
        const index = state ? state.index : null;
        if (index !== lastRouteCursorIndex) {
          lastRouteCursorIndex = index;
          // An index the PANEL wrote may sit under the panel; one the map
          // wrote is under the reader's own pointer already.
          if (index !== null && !mapWritesRouteIndex) keepRouteCursorInView();
        }
      };
      unsubscribeRouteCursor = cursor.subscribe(follow);
      follow(cursor.state());
      return;
    }
    paintRouteCursor(null);
  };

  /**
   * The route cursor's screen point on the map, for the leader line
   * (route_leader.js, SNOW-1019).
   *
   * Computed from the cursor's state rather than read back off the dot's
   * source, so a subscriber that runs before this module's own cursor
   * subscription still gets the new place.
   *
   * @returns {?{x: number, y: number}} Viewport px, or null with no open
   *   route, no index, the routes overlay off (for a saved route; a trip
   *   is drawn without it) or no slope record.
   */
  const routeCursorRawPoint = () => {
    // A trip's route is drawn with the routes overlay off (SNOW-1213), and
    // so is an SAC tour (SNOW-1286).
    if (!map || !routeCursorTarget) return null;
    if (!routeCursorTarget.trip && !routeCursorTarget.tour && !overlayState.routes) return null;
    const point = routeCursorFeature(routeCursorTarget.cursor.state().index);
    if (!point) return null;
    const px = map.project(point.geometry.coordinates);
    const container = map.getContainer();
    const rect = container && container.getBoundingClientRect
      ? container.getBoundingClientRect()
      : { left: 0, top: 0 };
    return px ? { x: rect.left + px.x, y: rect.top + px.y } : null;
  };

  /**
   * The route panel's bottom edge, px below the canvas's top, while it is
   * open; null while it is closed or not on the page (SNOW-1068).
   *
   * @param {{top: number}} canvas The map container's rect.
   * @returns {?number}
   */
  const routePanelBottom = (canvas) => {
    const rail = window.pwaRouteRail;
    if (!rail || !rail.isOpen || !rail.isOpen() || !rail.element) return null;
    if (!rail.element.getBoundingClientRect) return null;
    // SNOW-1099: on a phone the panel is a bottom sheet, which covers the
    // map's foot rather than its head — routeSheetTop below.
    if (rail.isSheet && rail.isSheet()) return null;
    const box = rail.element.getBoundingClientRect();
    if (!(box.height > 0)) return null;
    return box.bottom - canvas.top;
  };

  /**
   * The desktop route panel's box, viewport px, while it is open; null on
   * a phone, where the panel is a bottom sheet (routeSheetTop), and with
   * no panel (SNOW-1354).
   *
   * @returns {?{left: number, top: number, right: number, bottom: number}}
   */
  const routePanelBox = () => {
    const rail = window.pwaRouteRail;
    if (!rail || !rail.isOpen || !rail.isOpen() || !rail.element) return null;
    if (rail.isSheet && rail.isSheet()) return null;
    if (!rail.element.getBoundingClientRect) return null;
    const box = rail.element.getBoundingClientRect();
    if (!(box.height > 0)) return null;
    return { left: box.left, top: box.top, right: box.right, bottom: box.bottom };
  };

  /**
   * The example walkthrough's bar, viewport px, while it shows; null
   * otherwise (SNOW-1230).
   *
   * @returns {?DOMRect}
   */
  const exampleGuideBox = () => {
    const guide = document.getElementById('map-example-guide');
    if (!guide || guide.hidden || !guide.getBoundingClientRect) return null;
    const box = guide.getBoundingClientRect();
    return box.height > 0 ? box : null;
  };

  /**
   * The route sheet's top edge, viewport px, while the route panel is open
   * as the phone's bottom sheet; null otherwise (SNOW-1099).
   *
   * @returns {?number}
   */
  const routeSheetTop = () => {
    const rail = window.pwaRouteRail;
    if (!rail || !rail.isOpen || !rail.isOpen() || !rail.element) return null;
    if (!rail.isSheet || !rail.isSheet()) return null;
    if (!rail.element.getBoundingClientRect) return null;
    const box = rail.element.getBoundingClientRect();
    return box.height > 0 ? box.top : null;
  };

  /**
   * The map the route panel leaves visible, viewport px (SNOW-1019,
   * SNOW-1068).
   *
   * The canvas below the panel's measured bottom edge while a route is
   * open — the panel is pinned top-left, and its whole band counts as
   * covered across the map's width: simpler than a notch, and a dot
   * beside the panel is still worth panning clear of it. With no panel,
   * below the fit padding's top, where the search pill sits. Nothing
   * covers the foot any more: the controls there are roundels, not a band.
   *
   * @returns {?{left: number, top: number, right: number, bottom: number}}
   *   Null before the canvas is laid out.
   */
  const visibleMapRect = () => {
    const core = self.pwaRouteCursorMapCore;
    const container = map && map.getContainer ? map.getContainer() : null;
    if (!core || !container || !container.getBoundingClientRect) return null;
    const canvas = container.getBoundingClientRect();
    const panelBottom = routePanelBottom(canvas);
    const topInset = panelBottom === null
      ? FIT_PADDING.top
      : panelBottom + ROUTE_CURSOR_TOP_INSET_PX;
    return core.visibleRect(canvas, routeSheetTop(), topInset);
  };

  /**
   * The cursor dot's screen point, or null when it is not VISIBLE.
   *
   * Under the route panel's box or the top chrome counts as absent, so the
   * leader line drops its map stop rather than point at a dot nobody can
   * see; beside the panel it stands (SNOW-1354).
   * A canvas not yet laid out has no visible rect to test against, and
   * the point stands.
   *
   * @returns {?{x: number, y: number}}
   */
  const routeCursorScreenPoint = () => {
    const point = routeCursorRawPoint();
    if (!point) return null;
    const core = self.pwaRouteCursorMapCore;
    const container = map && map.getContainer ? map.getContainer() : null;
    if (!core || !container || !container.getBoundingClientRect) return point;
    // SNOW-1354: only the panel's own box hides the dot. The band across
    // the map's width that visibleMapRect keeps clear is for a pan; a dot
    // beside the panel, above its bottom edge, is in plain view, and the
    // leader used to drop for it.
    const rect = core.visibleRect(
      container.getBoundingClientRect(), routeSheetTop(), FIT_PADDING.top,
    );
    if (!rect) return point;
    const panel = routePanelBox();
    return core.isVisible(point, rect, panel ? [panel] : []) ? point : null;
  };

  // How far inside the visible map a panned-to dot lands, and how long the
  // pan takes. Short, and the zoom is kept: the reader is scrubbing a
  // rail, and the map only needs to keep the place in view.
  const ROUTE_CURSOR_PAN_MARGIN_PX = 24;
  // The gap below the route panel a panned-to dot must clear, px: the
  // map's own edge inset.
  const ROUTE_CURSOR_TOP_INSET_PX = 12;
  const ROUTE_CURSOR_PAN_MS = 250;

  /**
   * Pan the map, if it must, so the cursor's dot is not under the route panel.
   *
   * At most one pan in flight: an index arriving mid-pan is remembered
   * and checked once when the pan lands, never queued. Skipped while the
   * reader is dragging the map, which a pan would fight.
   *
   * @returns {void}
   */
  const keepRouteCursorInView = () => {
    const core = self.pwaRouteCursorMapCore;
    if (!core || !map || typeof map.panBy !== 'function') return;
    if (mapDragging) return;
    // SNOW-1099: a phone route sheet at FULL covers the whole map, so there
    // is no visible strip to pan the dot into; the camera stays put.
    const rail = window.pwaRouteRail;
    if (rail?.isSheet?.() && rail.element?.getAttribute('data-detent') === 'full') return;
    if (routeCursorPanInFlight) {
      routeCursorPanPending = true;
      return;
    }
    const offset = core.panOffset(
      routeCursorRawPoint(), visibleMapRect(), ROUTE_CURSOR_PAN_MARGIN_PX,
    );
    if (!offset) return;
    routeCursorPanInFlight = true;
    let landed = false;
    const land = () => {
      if (landed) return;
      landed = true;
      routeCursorPanInFlight = false;
      if (routeCursorPanPending) {
        routeCursorPanPending = false;
        keepRouteCursorInView();
      }
    };
    map.once('moveend', land);
    // moveend is not guaranteed (a pan interrupted by a gesture), so the
    // flag is also cleared a little after the pan's own duration.
    setTimeout(land, ROUTE_CURSOR_PAN_MS + 200);
    map.panBy([offset.x, offset.y], { duration: ROUTE_CURSOR_PAN_MS });
  };

  // SNOW-1019: the rail changed height (a point header replacing the
  // title). The dot may now sit under it, whoever wrote the
  // index — so the check runs regardless of the source, keeping only the
  // one-pan-in-flight and no-pan-while-dragging guards.
  document.addEventListener('snowdesk:route-rail-resized', () => {
    if (!routeCursorTarget || routeCursorTarget.cursor.state().index === null) return;
    if (!window.pwaRouteRail?.isOpen?.()) return;
    keepRouteCursorInView();
  });

  // The route panel's two zoom items (Hugo, 2026-11-27), each doing one
  // thing. Until then one item, Centre on route, picked between these two
  // by whether a point was placed, which Hugo found confusing.
  //   - ZOOM TO ROUTE (target `route`, and any ask that names none): frame
  //     the whole route, centred in the map the panel leaves visible, as a
  //     share arrival does (frameRouteLine), whether or not a point is
  //     placed. Since 2026-11-26 a tap on a route lights it and leaves the
  //     camera alone, so this is the way in to it.
  //   - ZOOM TO POINT (target `point`, offered only while one is placed):
  //     bring the point to the centre of the VISIBLE
  //     map (routeCentreRect) at the zoom where the line is drawn in
  //     slope classes (ROUTE_SLOPE_MINZOOM, z14), from further out or
  //     closer in alike, so the press always lands on the terrain view
  //     (Hugo, 2026-11-27; until then it never zoomed out). It was z12
  //     until Hugo found it on staging (2026-10-31): from z12 to z14 the
  //     bullseye only re-centred and the terrain never appeared, which
  //     was the point of pressing it.
  const ROUTE_CENTRE_ZOOM = ROUTE_SLOPE_MINZOOM;
  document.addEventListener('snowdesk:route-rail-centre', (event) => {
    const core = self.pwaRouteCursorMapCore;
    if (!map || !core || typeof map.easeTo !== 'function') return;
    const detail = /** @type {CustomEvent} */ (event).detail || {};
    if (detail.target !== 'point') {
      frameRouteLine(core.lineBounds(detail.coordinates));
      return;
    }
    const index = routeCursorTarget ? routeCursorTarget.cursor.state().index : null;
    const point = index === null ? null : routeCursorFeature(index);
    // The item is hidden with no point placed; a stale press does nothing.
    if (!point) return;
    const centre = core.centreTarget(point.geometry.coordinates, detail.coordinates);
    if (!centre) return;
    const container = map.getContainer();
    const canvas = container && container.getBoundingClientRect
      ? container.getBoundingClientRect()
      : null;
    map.easeTo({
      center: [centre[0], centre[1]],
      zoom: ROUTE_CENTRE_ZOOM,
      offset: canvas
        ? core.centreOffset(
          canvas,
          routeCentreRect(canvas),
          typeof map.getPadding === 'function' ? map.getPadding() : null,
        )
        : [0, 0],
    });
  });

  /**
   * The map the route panel leaves visible, for centring, viewport px.
   *
   * On a phone that is the strip above the sheet (visibleMapRect). On a
   * desktop the panel is the left column, so the visible map is to its
   * RIGHT, under the top chrome (columnRect); visibleMapRect, which the
   * cursor's pan reads, treats the panel as a band across the top instead.
   *
   * @param {DOMRect} canvas The map container's rect.
   * @returns {?{left: number, top: number, right: number, bottom: number}}
   */
  const routeCentreRect = (canvas) => {
    const rail = window.pwaRouteRail;
    const pinned = rail && rail.isOpen && rail.isOpen() && rail.element
      && !(rail.isSheet && rail.isSheet()) && rail.element.getBoundingClientRect;
    if (!pinned) return visibleMapRect();
    return self.pwaRouteCursorMapCore.columnRect(
      canvas, rail.element.getBoundingClientRect(), FIT_PADDING.top,
    );
  };

  // The selected region's outline recedes while a route is open and comes
  // back when it closes (choropleth_core.js, 2026-10-19). The rail announces
  // its open and close; a style swap re-installs the layer with the state
  // read at that moment, so only a change needs writing here.
  document.addEventListener('snowdesk:route-rail-changed', () => {
    if (!map || !map.getLayer('regions-line-selected')) return;
    const paint = self.pwaChoroplethCore.selectedOutlinePaint(
      !!window.pwaRouteRail?.isOpen?.(),
    );
    map.setPaintProperty('regions-line-selected', 'line-opacity', paint['line-opacity']);
  });

  // The map sheets' leader line (sheet_leader.js, Hugo, 24 Oct
  // 2026): a coordinate's screen point, and a way to hear the camera move
  // it. The sheet modules know nothing about MapLibre; this is their one
  // way to ask where a place is on screen.
  window.pwaMapProjection = Object.freeze({
    /**
     * Project a coordinate to viewport px.
     *
     * @param {Array<number>} lngLat [lng, lat].
     * @returns {?{x: number, y: number}} Null before the map exists.
     */
    project: (lngLat) => {
      if (!map || !Array.isArray(lngLat)) return null;
      const px = map.project(lngLat);
      const rect = map.getContainer().getBoundingClientRect();
      return px ? { x: rect.left + px.x, y: rect.top + px.y } : null;
    },
    /**
     * Call `fn` whenever the camera moves or the map resizes.
     *
     * @param {function(): void} fn
     * @returns {function(): void} Removes the listeners.
     */
    onChange: (fn) => {
      if (!map) return () => {};
      map.on('move', fn);
      map.on('resize', fn);
      return () => {
        map.off('move', fn);
        map.off('resize', fn);
      };
    },
  });

  // SNOW-1019: the leader line's bridge to the map — the cursor dot's
  // screen point, and a way to hear the camera move it.
  window.pwaRouteCursorMap = Object.freeze({
    point: routeCursorScreenPoint,
    /**
     * Call `fn` whenever the camera moves or the map resizes.
     *
     * @param {function(): void} fn
     * @returns {function(): void} Removes the listeners.
     */
    onChange: (fn) => {
      if (!map) return () => {};
      map.on('move', fn);
      map.on('resize', fn);
      return () => {
        map.off('move', fn);
        map.off('resize', fn);
      };
    },
  });

  /**
   * Whether a pointer on the map may speak to the open route's cursor.
   *
   * Only while the rail is open on that route, and only while the routes
   * overlay is drawn — a pointer over a route the reader switched off is
   * over nothing.
   *
   * @returns {boolean}
   */
  const routeCursorLive = () => !!(
    routeCursorTarget
    // SNOW-1213: a trip's line has no overlay switch; it is always drawn.
    // SNOW-1286: nor has an SAC tour's, so a tap on the open tour placed no
    // point with the routes overlay off — it opened the tour again.
    && (routeCursorTarget.trip || routeCursorTarget.tour || overlayState.routes)
    && window.pwaRouteRail?.isOpen?.()
    && window.pwaRouteRail.cursor?.() === routeCursorTarget.cursor
  );

  /**
   * The open route's sample nearest a screen point (SNOW-1019).
   *
   * Every segment's middle is projected to the screen and the nearest
   * taken, so the answer is "which bit of line is under the pointer" in
   * the pixels the reader sees.
   *
   * @param {{x: number, y: number}} point The pointer, in screen px.
   * @param {number} [maxPx] Beyond this distance nothing is near.
   * @returns {?number} A sample index, or null.
   */
  const routeSampleAt = (point, maxPx) => {
    const core = self.pwaRouteCursorMapCore;
    if (!core || !routeCursorTarget || !routeCursorTarget.midpoints.length) return null;
    const projected = routeCursorTarget.midpoints.map((m) => {
      if (!m) return null;
      const px = map.project(m);
      return px ? { x: px.x, y: px.y } : null;
    });
    return core.nearestSample(projected, point, maxPx);
  };

  // The sources the route cursor is drawn from: the routes overlay's, and
  // the trip arrival's (SNOW-1213), which has no overlay switch to share.
  // paintRouteCursor writes the point to whichever the open route is drawn
  // from and empties the other.
  const ROUTE_CURSOR_SOURCE = 'route-cursor-point';
  const TRIP_ROUTE_CURSOR_SOURCE = 'trip-route-cursor-point';

  /**
   * Add the route cursor's source and layers (SNOW-1019, SNOW-1145).
   *
   * Called by installRoutesLayer for the routes overlay, and by
   * installTripRouteLayers for a trip arrival's route (SNOW-1213), so a
   * point placed on a trip shows on the map as it does on a saved route.
   * Idempotent on the source.
   *
   * @param {string} sourceId The cursor's source.
   * @param {string} prefix The layer ids' prefix.
   * @param {boolean} visible Whether the layers start visible.
   * @returns {void}
   */
  const installRouteCursorLayers = (sourceId, prefix, visible) => {
    if (map.getSource(sourceId)) return;
    map.addSource(sourceId, {
      type: 'geojson',
      data: routeCursorDataFor(sourceId),
    });
    // SNOW-1145: from ROUTE_SLOPE_MINZOOM the cursor IS its segment — the
    // 25 m the point card describes, drawn along its own path in its
    // class colour inside a white band and a dark casing. Square ends
    // ('butt'), so where the segment starts and stops is unambiguous, and
    // two consecutive indices meet end to end at their shared boundary.
    // The widths keep the class colour wider than the slope line under it
    // and the white band clear of it at every zoom. Below the minzoom the
    // line is drawn in legs and a segment is a few pixels: the dot stays.
    const cursorSegmentLayers = [
      [prefix + '-cursor-segment-casing', ROUTE_CASING_COLOUR, 13.2, 15.5],
      [prefix + '-cursor-segment-halo', ROUTE_CURSOR_HALO, 10.2, 12.5],
      [prefix + '-cursor-segment', null, 5.7, 8],
    ];
    for (const [id, colour, z12, z16] of cursorSegmentLayers) {
      map.addLayer({
        id,
        type: 'line',
        source: sourceId,
        minzoom: ROUTE_SLOPE_MINZOOM,
        filter: ['==', ['geometry-type'], 'LineString'],
        layout: {
          visibility: visible ? 'visible' : 'none',
          'line-cap': 'butt',
          'line-join': 'round',
        },
        paint: {
          'line-color': colour || ['coalesce', ['get', 'colour'], ROUTE_LINE_COLOUR],
          'line-width': ['interpolate', ['linear'], ['zoom'], 12, z12, 16, z16],
        },
      });
    }
    // SNOW-1354: and a ring round the segment, a hairline: 2 px of white
    // over a 3.5 px ink outline at 0.8, so 0.75 px of ink shows either side.
    // At z14 the 25 m are about 5 px of line, a square on a line already
    // cut into colours; the ring is what the eye finds. Not in the
    // segment's class colour, which vanishes on a run of the same class.
    // Only where the segment is drawn: a route never sampled keeps its
    // own ring below.
    for (const [id, colour, width, opacity] of [
      [prefix + '-cursor-ring-casing', ROUTE_CASING_COLOUR, 3.5, 0.8],
      [prefix + '-cursor-ring', ROUTE_CURSOR_HALO, 2, 1],
    ]) {
      map.addLayer({
        id,
        type: 'circle',
        source: sourceId,
        minzoom: ROUTE_SLOPE_MINZOOM,
        filter: ['all', ['==', ['geometry-type'], 'Point'], ['to-boolean', ['get', 'segment']]],
        layout: {
          visibility: visible ? 'visible' : 'none',
        },
        paint: {
          'circle-opacity': 0,
          'circle-radius': ['interpolate', ['linear'], ['zoom'], ROUTE_SLOPE_MINZOOM, 14, 16, 17],
          'circle-stroke-color': colour,
          'circle-stroke-width': width,
          'circle-stroke-opacity': opacity,
        },
      });
    }
    // SNOW-1064: the ring's white under-stroke from ROUTE_SLOPE_MINZOOM,
    // so a ring in the 30–35° yellow still reads over the yellow line it
    // sits on. Below the minzoom the filled dot carries its own halo.
    map.addLayer({
      id: prefix + '-cursor-point-halo',
      type: 'circle',
      source: sourceId,
      minzoom: ROUTE_SLOPE_MINZOOM,
      filter: ['==', ['geometry-type'], 'Point'],
      layout: {
        visibility: visible ? 'visible' : 'none',
      },
      paint: {
        'circle-opacity': 0,
        'circle-radius': 7,
        'circle-stroke-color': ROUTE_CURSOR_HALO,
        'circle-stroke-width': 5.5,
        // SNOW-1145: no ring where the segment is drawn instead.
        'circle-stroke-opacity': ['case', ['to-boolean', ['get', 'segment']], 0, 1],
      },
    });
    map.addLayer({
      id: prefix + '-cursor-point',
      type: 'circle',
      source: sourceId,
      filter: ['==', ['geometry-type'], 'Point'],
      layout: {
        visibility: visible ? 'visible' : 'none',
      },
      // SNOW-1064: from ROUTE_SLOPE_MINZOOM the route is drawn per 25 m
      // segment in slope classes, so a filled dot would cover the very
      // segment the point header describes. There the dot becomes a RING
      // in the segment's class colour with a clear centre, so the line's
      // colour under it shows through. Below it the dot stays filled.
      // SNOW-1145: on a sampled route the ring gives way to the segment
      // itself (the layers above); only a route never sampled keeps it.
      paint: {
        // The slope class of the segment under the cursor (SNOW-1052), the
        // colour the point header's outer ring lights; the route's own colour
        // when the feature carries none.
        'circle-color': ['coalesce', ['get', 'colour'], ROUTE_LINE_COLOUR],
        'circle-opacity': ['step', ['zoom'], 1, ROUTE_SLOPE_MINZOOM, 0],
        'circle-radius': ['step', ['zoom'], 6, ROUTE_SLOPE_MINZOOM, 7],
        'circle-stroke-color': [
          'step', ['zoom'],
          ROUTE_CURSOR_HALO,
          ROUTE_SLOPE_MINZOOM, ['coalesce', ['get', 'colour'], ROUTE_LINE_COLOUR],
        ],
        'circle-stroke-width': ['step', ['zoom'], 2, ROUTE_SLOPE_MINZOOM, 3],
        'circle-stroke-opacity': [
          'step', ['zoom'],
          1,
          ROUTE_SLOPE_MINZOOM, ['case', ['to-boolean', ['get', 'segment']], 0, 1],
        ],
      },
    });
  };

  // SNOW-687: install the saved-routes layer — one GeoJSON source of
  // LineStrings (routes:geojson), drawn as TWO ``line`` layers.
  //
  // The casing is added FIRST so MapLibre paints it underneath: a wider,
  // translucent dark under-stroke, with the route colour over it. One
  // stroke on its own is unreadable somewhere — a mid-saturation line
  // vanishes into the choropleth's orange band, and a pale one into a
  // white satellite basemap — and the casing is what lets a single colour
  // work over both. Both widths are zoom-interpolated so the line stays a
  // hairline at country scale and a followable track at valley scale.
  //
  // Idempotent, like installFavouritesLayer: early-returns on an existing
  // source, so the lazy load, the basemap-swap re-install and any later
  // refresh can all call it without duplicating layers.
  const installRoutesLayer = (geojson) => {
    if (!geojson || map.getSource('routes')) return;
    routesGeojsonCache = geojson;
    map.addSource('routes', { type: 'geojson', data: routesSourceData(geojson) });
    // SNOW-1212: the line layers are the shared drawing's
    // (route_drawing_core.js), which the trip page and the meeting picker
    // draw a route with too: the flat casing and line, the legs' own
    // casing, the climb and descent cores, and the slope classes from
    // ROUTE_SLOPE_MINZOOM.
    //
    // SNOW-1218: a pending share — followed, not yet saved — is drawn by
    // the same layers as a route you own, in the same colours, so the
    // flat filters are the drawing's own (`flatFilter`: a route that
    // carries `legs` leaves the flat line and its casing). SNOW-764 drew
    // it as a teal dash in a layer of its own; what says "this one is not
    // yours yet" now is the panel's Save, not the line.
    //
    // The legs and their transitions are SNOW-1017's, replacing SNOW-910's
    // slope-coloured segments; the classes came back from z14 on
    // 2026-09-30. docs/decisions/legs-not-slope-classes-on-the-map.md has
    // both.
    const drawing = self.pwaRouteDrawingCore;
    const drawingOptions = {
      prefix: 'routes',
      sources: {
        route: 'routes',
        legs: 'route-legs',
        slopes: 'routes-slopes',
        transitions: 'route-transitions',
        endpoints: 'route-endpoints',
        // SNOW-994: a recorded route's lift rides, over its legs.
        lifts: 'route-lifts',
        // SNOW-1723: the day's risk marks, under the line.
        risk: ROUTE_RISK_SOURCE_ID,
      },
      visible: overlayState.routes,
      textFont: overlayTextFont,
    };
    map.addSource('route-legs', {
      type: 'geojson',
      data: routeLegsFor(geojson),
    });
    map.addSource('routes-slopes', { type: 'geojson', data: routeSlopesFor(geojson) });
    map.addSource('route-lifts', { type: 'geojson', data: routeLiftsFor(geojson) });
    map.addSource(ROUTE_RISK_SOURCE_ID, { type: 'geojson', data: routeRiskFor(geojson) });
    const lineLayerDefs = drawing.lineLayers(drawingOptions);
    for (const layer of lineLayerDefs) map.addLayer(layer);
    // SNOW-1731: every trip's line at rest, between the routes' flat line
    // and the selected route's legs.
    installTripLines();
    // SNOW-1019: the route cursor on the map — the cursor index as a dot
    // on the open route's line. Its own source, filled from module state
    // by paintRouteCursor, so a basemap re-install repaints the current
    // index. Over every line layer; under the point marks installed after
    // this, which the reader orients by. SNOW-1052 removed the highlighted
    // stretch (`route-cursor-selection`) a rail selection drew here.
    installRouteCursorLayers(ROUTE_CURSOR_SOURCE, 'routes', overlayState.routes);
    syncRouteLegLegend();

    // SNOW-1017: the numbered transitions — a circle at each point where
    // one leg ends and the next begins, numbered 1 to legs − 1 along the
    // track, so "transition 2" on the map is the one between legs 2 and 3
    // on the rail. Under the endpoint markers: a transition is where the
    // route changes activity, which the reader plans around less than
    // where it starts.
    map.addSource('route-transitions', {
      type: 'geojson',
      data: routeTransitionsFor(geojson),
    });
    // SNOW-687 follow-up: the start dot and finish flag. Their own point
    // source, derived from the same payload — MapLibre cannot symbolise
    // "the ends of a LineString" (`symbol-placement: 'line'` repeats a
    // symbol ALONG one, which is a different thing), so the endpoints are
    // computed once here and kept beside the lines.
    drawing.ensureMarkerImages(map);
    map.addSource('route-endpoints', {
      type: 'geojson',
      data: routeEndpointsFor(geojson),
    });
    // The fits that frame a route — a share arrival (activateRoute), a
    // routes-panel row (pwaMapFocus) and Zoom to route — have no cap,
    // so the camera comes to rest far enough in for the transitions'
    // minzoom. A tap frames nothing (2026-11-26): the reader already
    // chose the scale, and the route they tapped is lit.
    const markLayerDefs = drawing.markLayers(drawingOptions);
    for (const layer of markLayerDefs) map.addLayer(layer);
    // A copy of each paint: what the map is handed is the map's to change.
    // SNOW-1731: and each layer's own filter, which the selection adds to.
    routeLayerDefs = lineLayerDefs.concat(markLayerDefs).map(
      (layer) => ({
        id: layer.id, type: layer.type, filter: layer.filter, paint: { ...(layer.paint || {}) },
      }),
    );
    refreshRouteRisk();
    // A basemap swap re-installs these with their own opacities: the
    // selection is painted over them again (and, SNOW-1731, the filters
    // that keep a line at rest flat).
    paintRouteSelection();
    syncLineKey();
    // The lines were just added on top of everything, so lift the pin
    // layers back over them — a favourite star or a report pin sitting on
    // a route must stay visible and stay tappable (MARKER_EXCLUSION_LAYERS
    // gives them the tap, and burying them would make that invisible).
    raiseMarkerLayers();
    // Same one-install-function-announces rule installFavouritesLayer
    // carries: every path that gets these lines onto the map (or explicitly
    // hides them) ends here, so the roundels' overlay state is settled from
    // one place.
    announceOverlayVisibility();
  };

  // ==== SNOW-828: the trip a ?trip= / ?trip_share= arrival is drawing ====
  //
  // A trip's route is NOT part of the routes overlay. It has no switch in
  // the layers menu, no row in the routes panel and no entry in
  // ``overlayState``, because it is not a thing the visitor keeps — it is
  // one route, drawn because they arrived on a link that named it, and gone
  // on the next navigation. Folding it into the routes source would have
  // reused the line, the popup and the fit for free, and it is the option
  // this ticket rejected: it would put trips inside the routes app's feed
  // and make an owner-scoped endpoint conditionally not (see
  // apps/trips/views.py's own note beside the two endpoints).
  //
  // So: its own source, its own layers, its own cache for the styledata
  // re-install. The line is painted in the SAME colours as an owned route,
  // deliberately — it is a route, and inventing a third route colour would
  // make the map's palette say something it does not mean. What identifies
  // it is the arrival banner, which names the trip and links back to it.
  const TRIP_ROUTE_SOURCE = 'trip-route';
  const TRIP_MEETING_SOURCE = 'trip-meeting';
  const TRIP_MEETING_ICON = 'trip-meeting-point';
  // SNOW-1213: the trip line's layers a tap can land on — the shared
  // drawing's line layers under the trip's prefix. A tap on any of them
  // opens the route panel for the trip, read-only.
  // SNOW-1731: every trip's line at rest (installTripLines). A tap on one
  // opens that trip's sheet.
  const TRIP_LINES_TAP_LAYERS = Object.freeze([
    'trip-lines-recorded',
    'trip-lines-planned',
    'trip-lines-lift',
  ]);
  const TRIP_ROUTE_TAP_LAYERS = Object.freeze([
    'trip-route-line',
    'trip-route-leg-climb',
    'trip-route-leg-descent',
    'trip-route-slope-line',
    'trip-route-slope-unknown',
    // A ride: the route's own line stops at its stations.
    'trip-route-lift',
  ]);

  // The last-fetched trip collection, for the basemap-swap re-install. Null
  // for every visit that did not arrive on a trip link, which is almost all
  // of them — and the guard the styledata handler reads.
  let tripRouteGeojsonCache = null;
  // SNOW-1563: where that collection was read from, so Trip notes and
  // Upload GPX can have it read again.
  let tripRouteFetchUrl = null;

  /**
   * Register the meeting-point icon, once.
   *
   * The same recoloured start dot the trip page uses
   * (`static/js/trip_map.js`), from the same core and at the same size, so
   * the marker a reader saw on the trip page is the marker they find on the
   * map. Registered under an id of its own rather than reusing the route
   * drawing's start icon: that one is the START of a track, and a meeting
   * point is not — they coincide often and mean different things.
   */
  const ensureTripMeetingImage = () => {
    const core = self.pwaRouteMarkersCore;
    if (!core || map.hasImage(TRIP_MEETING_ICON)) return;
    map.addImage(
      TRIP_MEETING_ICON,
      core.startDotPixels(...cssColourChannels(ROUTE_LINE_COLOUR)),
      { pixelRatio: core.PIXEL_RATIO },
    );
  };

  /**
   * Install the trip's route and its meeting marker.
   *
   * Idempotent on the source, like every other install function here, so
   * the fetch path and the basemap-swap re-install can both call it.
   *
   * Always visible: there is no switch that could have turned it off, and
   * an arrival that drew a hidden line would be a link to nothing.
   *
   * @param {?Object} geojson The FeatureCollection from the trips endpoint.
   */
  const installTripRouteLayers = (geojson) => {
    if (!geojson || map.getSource(TRIP_ROUTE_SOURCE)) return;
    tripRouteGeojsonCache = geojson;
    ensureTripMeetingImage();
    const features = geojson.features || [];
    const ofKind = (kind) => ({
      type: 'FeatureCollection',
      features: features.filter((f) => f && f.properties && f.properties.kind === kind),
    });
    // SNOW-1213: the route as the shared drawing draws every route — its
    // legs, slope classes from z14, the transitions and the two ends —
    // under the trip's own prefix, so none of it is in the routes overlay.
    self.pwaRouteDrawingCore.install(map, ofKind('route'), {
      prefix: TRIP_ROUTE_SOURCE,
      textFont: overlayTextFont,
      // A recorded day's lift rides, teal at every zoom: its slope classes
      // leave a ride out.
      lifts: true,
    });
    // The cursor over the line, as on a saved route, and always visible.
    installRouteCursorLayers(TRIP_ROUTE_CURSOR_SOURCE, 'trip-route', true);
    map.addSource(TRIP_MEETING_SOURCE, { type: 'geojson', data: ofKind('meeting') });
    map.addLayer({
      id: 'trip-route-meeting',
      type: 'symbol',
      source: TRIP_MEETING_SOURCE,
      layout: {
        'icon-image': TRIP_MEETING_ICON,
        // No minzoom, unlike the route endpoints: there is exactly one of
        // these on the map and it is the thing the reader most needs to
        // find, so it stays visible at every zoom the arrival can land on.
        'icon-allow-overlap': true,
        'icon-ignore-placement': true,
      },
    });
    // The lines went on top of everything — lift the pins back over them,
    // for the reason installRoutesLayer states.
    raiseMarkerLayers();
  };

  /**
   * Put an edited tour's route Feature in place of the drawn one (SNOW-1562).
   *
   * The cache the panel opens from, and the line's sources, re-installed
   * from it: the shared drawing's install is guarded on its source, so the
   * trip's layers are taken down first and drawn again from the new line.
   *
   * @param {Object} feature The Feature trips:edit_route answered.
   */
  const replaceTripRouteFeature = (feature) => {
    if (!tripRouteGeojsonCache) return;
    const next = {
      ...tripRouteGeojsonCache,
      features: (tripRouteGeojsonCache.features || []).map(
        (f) => (f && f.properties && f.properties.kind === 'route' ? feature : f),
      ),
    };
    removeTripRouteLayers();
    installTripRouteLayers(next);
  };

  /**
   * Take the drawn trip's layers and sources off the map, if any are on it.
   *
   * The shared drawing's install is guarded on its source, so a line drawn
   * again — an edited tour (replaceTripRouteFeature) or another trip opened
   * from Saved (showTripRoute) — is taken down first.
   *
   * @returns {void}
   */
  const removeTripRouteLayers = () => {
    const style = map.getStyle ? map.getStyle() : null;
    ((style && style.layers) || []).forEach((layer) => {
      if (layer.id.startsWith('trip-route')) map.removeLayer(layer.id);
    });
    Object.keys((style && style.sources) || {}).forEach((id) => {
      if (id.startsWith('trip-route') || id === TRIP_MEETING_SOURCE) map.removeSource(id);
    });
  };

  /**
   * The trip's route feature, as the trips endpoint sent it, or null.
   *
   * What a tap on the trip's line opens the route panel with (SNOW-1213):
   * the whole feature, with its name, figures, slope record and legs, not
   * the tile's clipped copy MapLibre hands the tap.
   *
   * @returns {?Object}
   */
  const tripRouteFeature = () => (
    ((tripRouteGeojsonCache && tripRouteGeojsonCache.features) || []).find(
      (f) => f && f.properties && f.properties.kind === 'route',
    ) || null
  );

  // ==== SNOW-1278: the SAC tour a reader opened ====
  //
  // "Find a route" (static/js/ski_tours.js) opens a tour in the route panel
  // before anyone has saved it. Like a trip's route it is in no overlay and
  // has no uuid: one feature, drawn by the shared drawing under a prefix of
  // its own, with a cursor of its own, so the panel's point lands on it as
  // on a saved route. Opening another route, or closing the panel, stops
  // drawing it.
  const TOUR_ROUTE_SOURCE = 'ski-tour-route';
  const TOUR_ROUTE_CURSOR_SOURCE = 'ski-tour-route-cursor-point';
  const TOUR_ROUTE_TAP_LAYERS = Object.freeze([
    'ski-tour-route-line',
    'ski-tour-route-leg-climb',
    'ski-tour-route-leg-descent',
    'ski-tour-route-slope-line',
    'ski-tour-route-slope-unknown',
  ]);
  // The open tour's Feature, as routes:ski_tour_feature answered it, or null.
  let tourRouteFeature = null;

  /**
   * Draw the open tour, installing its layers the first time (and after a
   * basemap swap) and replacing their data after that.
   *
   * @returns {void}
   */
  const paintTourRoute = () => {
    const core = self.pwaRouteDrawingCore;
    if (!core) return;
    const collection = {
      type: 'FeatureCollection',
      features: tourRouteFeature ? [tourRouteFeature] : [],
    };
    const ids = core.sourceIds(TOUR_ROUTE_SOURCE);
    // Only installing waits for the style. isStyleLoaded() is false while
    // any source is still fetching tiles, so gating the update on it left
    // a closed tour drawn whenever the panel shut during a load.
    if (!map.getSource(ids.route)) {
      if (!tourRouteFeature || !map.isStyleLoaded()) return;
      // SNOW-1307: in SAC's colours, so a tour reads as SAC's and the
      // reader's own routes stand apart from it; and undashed, because a
      // dash on SAC's maps means "take extra care".
      const legs = self.pwaRouteLegsCore;
      core.install(map, collection, {
        prefix: TOUR_ROUTE_SOURCE,
        textFont: overlayTextFont,
        colours: legs
          ? { climb: legs.SAC_CLIMB_COLOUR, descent: legs.SAC_DESCENT_COLOUR, line: legs.SAC_CLIMB_COLOUR }
          : undefined,
        solidClimb: true,
        // SNOW-1354: a white halo, so the open tour stands off the tours
        // network beside it, drawn in the same blues.
        halo: true,
      });
      installRouteCursorLayers(TOUR_ROUTE_CURSOR_SOURCE, TOUR_ROUTE_SOURCE, true);
      raiseMarkerLayers();
      return;
    }
    const data = core.sourceData(collection);
    for (const key of Object.keys(ids)) {
      const source = map.getSource(ids[key]);
      if (source) source.setData(data[key]);
    }
  };

  /**
   * Stop drawing the open tour, if there is one.
   *
   * @returns {void}
   */
  const clearTourRoute = () => {
    if (!tourRouteFeature) return;
    tourRouteFeature = null;
    paintTourRoute();
    document.dispatchEvent(new CustomEvent('snowdesk:ski-tour-closed', { detail: null }));
  };

  /**
   * Open a tour in the route panel and draw it.
   *
   * @returns {void}
   */
  const activateTourRoute = () => {
    if (!tourRouteFeature) return;
    window.pwaRouteRail?.open(tourRouteFeature, { claim: tourRouteClaim });
    bindRouteCursor({ tour: true });
  };
  // The tour's Save control, seated in the panel's claim slot.
  let tourRouteClaim = null;

  // The gap a framed line keeps from the open route panel's edge, px.
  const FRAME_PANEL_CLEARANCE = 24;

  /**
   * Reserve the map's own controls in a fit's padding, in place: the date
   * row where it is a band along the foot (a desktop's, with the scrubber)
   * and the roundel column down the left. Measured, and only while shown:
   * on a phone an open route sheet hides both, and its own top is
   * reserved by paddingClearingRail.
   *
   * @param {{top: number, right: number, bottom: number, left: number}} padding
   * @param {DOMRect} canvas The map container's box.
   * @returns {void}
   */
  const reserveMapChrome = (padding, canvas) => {
    const shown = (el) => {
      if (!el || !el.getBoundingClientRect) return null;
      if (typeof el.checkVisibility === 'function' && !el.checkVisibility({ visibilityProperty: true })) return null;
      const box = el.getBoundingClientRect();
      return box.width > 0 && box.height > 0 ? box : null;
    };
    const dateRow = shown(document.getElementById('map-date-row'));
    if (dateRow && dateRow.top > canvas.top + canvas.height / 2) {
      reserveFitEdge(padding, 'bottom', 'top', canvas.bottom - dateRow.top, canvas.height);
    }
    const column = shown(document.getElementById('map-saved-rail'));
    if (column && column.left < canvas.left + canvas.width / 2) {
      reserveFitEdge(padding, 'left', 'right', column.right - canvas.left, canvas.width);
    }
  };

  /**
   * Frame a route's whole line, centred in the map the route panel leaves
   * visible (Hugo, 2026-10-31): what a share arrival does, and what Zoom
   * to route does. A tap on a saved route no longer does (2026-11-26), nor
   * does opening an SAC tour (2026-11-29): each lights its line. It zooms
   * in or out as the line needs; there is no cap
   * (SNOW-972: a route's own marks have minzooms a cap would starve).
   *
   * @param {?number[]} bounds The line's [west, south, east, north].
   * @param {{bottom?: number}} [options] ``bottom``: px an overlay covers
   *   at the map's foot, reserved beyond the panel's own.
   * @returns {void}
   */
  const frameRouteLine = (bounds, { bottom = 0 } = {}) => {
    if (!map || !Array.isArray(bounds) || bounds.length !== 4) return;
    if (!bounds.every((n) => Number.isFinite(n))) return;
    const padding = paddingClearingRail();
    const container = map.getContainer ? map.getContainer() : null;
    const canvas = container ? container.getBoundingClientRect() : null;
    if (canvas && canvas.height > 0 && canvas.width > 0) {
      // An overlay covering the map's foot.
      if (bottom > 0) reserveFitEdge(padding, 'bottom', 'top', bottom, canvas.height);
      reserveMapChrome(padding, canvas);
      // paddingClearingRail reserves the panel to its very edge, which put
      // an end of the line half under it: a margin beyond it, too.
      if (routePanelBottom(canvas) !== null) {
        reserveFitEdge(padding, 'top', 'bottom', FRAME_PANEL_CLEARANCE, canvas.height);
      }
      if (routeSheetTop() !== null) {
        reserveFitEdge(padding, 'bottom', 'top', FRAME_PANEL_CLEARANCE, canvas.height);
      }
    }
    map.fitBounds([[bounds[0], bounds[1]], [bounds[2], bounds[3]]], {
      padding: beyondCameraPadding(padding),
      duration: 400,
    });
  };

  window.pwaSkiTourRoute = Object.freeze({
    /**
     * Open a tour's Feature in the route panel and draw it on the map.
     * Called again with the sampled Feature, it refills the open panel.
     *
     * The camera stays where it is (Hugo, 2026-11-29), as a tap on a
     * saved route leaves it: the tour is lit and the rest dimmed, and Zoom
     * to route, in the panel's "…" menu, frames it on request.
     *
     * @param {Object} feature From routes:ski_tour_feature.
     * @param {{claim?: ?Node}} [options] `claim` is the Save control.
     * @returns {boolean} Whether the panel opened.
     */
    open(feature, options) {
      if (!feature || !window.pwaRouteRail) return false;
      const opts = options || {};
      const index = routeCursorTarget && routeCursorTarget.tour
        ? routeCursorTarget.cursor.state().index
        : null;
      tourRouteFeature = feature;
      tourRouteClaim = opts.claim || null;
      paintTourRoute();
      activateTourRoute();
      // A refill keeps the point the reader had placed.
      if (index !== null && routeCursorTarget && routeCursorTarget.tour) {
        routeCursorTarget.cursor.setIndex(index);
      }
      return true;
    },
    /** @returns {?string} The open tour's uuid, or null. */
    openUuid: () => (
      tourRouteFeature && tourRouteFeature.properties
        ? tourRouteFeature.properties.tour_uuid || null
        : null
    ),
  });

  // The panel closing — its ×, Escape, a tap on the map — ends the tour.
  document.addEventListener('snowdesk:route-rail-changed', () => {
    if (window.pwaRouteRail && !window.pwaRouteRail.isOpen()) clearTourRoute();
  });

  /**
   * Honour a ``/?trip=<uuid>`` or ``/?trip_share=<token>`` arrival
   * (SNOW-828): fetch the trip's route, draw it, frame it and open its
   * panel, on the trip's day (SNOW-1579).
   *
   * The way OUT of a trip page's 320px canvas. For a recipient that
   * canvas is the ONLY place the route is ever rendered, so every
   * limitation of it — no layers, no danger overlay, no scrubber — is the
   * whole experience of looking at the terrain rather than a summary of
   * it. This is what makes it a summary.
   *
   * TRANSIENT, and that is the design rather than a shortcut. The
   * parameter is stripped before the fetch even resolves, nothing is
   * written to the session, and a reload of the bare ``/`` shows no trip.
   * A route share persists because it is an offer awaiting a decision
   * with nowhere else to live; a trip has a durable page of its own, and
   * the panel this opens names it and leads back to it.
   *
   * SNOW-1579: ONE SHEET. The arrival opens the trip's panel as a Trips row
   * in Saved does (window.pwaTripOpener); the arrival banner SNOW-828 drew
   * over the map's foot is gone, since the panel already names the trip.
   *
   * With ``&observe=1`` (SNOW-1570, the trip page's Add observation) the
   * trip opens with its panel and the panel's Add observation starts; with
   * ``&tool=edit`` (SNOW-1732) its edit opens: Edit recording on a
   * recording (SNOW-1741), Edit route otherwise.
   *
   * Silent in every case it cannot satisfy, exactly as the favourite and
   * route-share deep links are. A revoked or expired token answers 404
   * and a trip the viewer is not on answers 403 or 404 — none of which
   * this can explain better than the trip page itself can, and all of
   * which would be a puzzle rather than an explanation if announced over
   * a map the visitor may have meant to open anyway.
   *
   * Declared here beside ``installTripRouteLayers`` rather than up with
   * the other deep links, because unlike them it reaches no popup
   * machinery — but INVOKED from the same place they are, inside
   * the boot handler (``onFirstStyleLoad``), where the style is ready to take the source it
   * adds.
   *
   * @returns {Promise<void>}
   */
  const openTripDeepLink = async () => {
    const core = self.pwaTripDeepLinkCore;
    if (!core) return;
    const link = core.read(location.search);
    if (!link) return;

    // Stripped FIRST, before anything can fail: a parameter left in the
    // address bar is a standing instruction, and a fetch that 404s must
    // not leave one behind to be re-honoured on the next refetch.
    const query = core.strip(location.search);
    history.replaceState(null, '', location.pathname + query + location.hash);

    // SNOW-1570: the trip page's Add observation. The trip opens with its
    // panel, as a Trips row in Saved opens it (window.pwaTripOpener), and
    // the panel starts its Add observation, as trips_panel.js's
    // handleObserve does.
    // With no opener, or one that could not draw the trip, it falls
    // through to the plain arrival below.
    // SNOW-1732: and Edit route or Edit recording (`&tool=edit`), from the
    // trip page, a Saved row or an upload card: the panel opens on it.
    if ((link.observe || link.tool) && window.pwaTripOpener) {
      let drawn = false;
      try {
        drawn = await window.pwaTripOpener.open(link.value);
      } catch (err) {
        drawn = false;
      }
      if (drawn) {
        const rail = window.pwaRouteRail;
        if (link.tool && rail && typeof rail.openTool === 'function') {
          rail.openTool(link.tool);
        } else if (rail && typeof rail.addObservation === 'function') {
          rail.addObservation();
        }
        return;
      }
    }

    const url = core.endpointFor(link, TRIP_ROUTE_URL_TEMPLATES);
    if (!url) return;
    await showTripRoute(url);
  };

  // Bumped by every showTripRoute; see the guard at its top.
  let tripShowGeneration = 0;

  // ==== SNOW-1579: the trip a reader is viewing, and its day ====
  //
  // "View on the map" shows a trip on its own day: the date row moves to
  // it (a day with no data included, in the date row's usual no-data
  // state), and losing the trip's selection moves it back. A tap on the
  // trip's line at rest, or its row in Saved → Routes, opens it without
  // moving the day (SNOW-1731).
  //
  // `openTrip` is the trip on the panel now, or null: `uuid` is the trip's
  // own (null for a link-holder), whose line at rest gives way to its
  // drawn layers. SNOW-1731 dropped SNOW-1579's `savedUuid`: the trip's own
  // line is always the one selected, never a route saved from it.
  let openTrip = null;
  // The day the map showed before the FIRST trip was opened: `date` is its
  // `?d=`, or null when the address bar named no day (a bare URL, today).
  // A second trip opened over the first keeps this record, so closing
  // returns to the day before either.
  // SNOW-1742: `movedTo` is the day the last trip moved the row to,
  // `recorded` says whether that trip is a recording (its Feature's
  // `recorded`), and `readerMoved` turns true once the reader picks another
  // day while a recording is open: closing it then keeps the day they moved
  // to. A planned trip still puts the earlier day back (SNOW-1579).
  let tripDayRecord = null;
  // True while showTripRoute swaps one trip for the next: the close of the
  // first trip's panel is not the reader leaving the trip.
  let tripReplacing = false;
  // The boot handler's opener, set once it exists (it declares it):
  // `trip` opens the trip's panel (activateTripRoute).
  let tripSheetOpeners = null;

  /**
   * Move the date row through the scrubber's `snowdesk:scrub-to`.
   *
   * @param {string} dateKey `YYYY-MM-DD`.
   * @param {{silent?: boolean, clear?: boolean}} [options] As the listener
   *   in map_scrubber.js takes them.
   * @returns {void}
   */
  const scrubTo = (dateKey, options = {}) => {
    document.dispatchEvent(new CustomEvent('snowdesk:scrub-to', {
      detail: { date: dateKey, ...options },
    }));
  };

  /**
   * Whether the panel still shows the trip being viewed: its own line.
   *
   * @returns {boolean}
   */
  const tripStillSelected = () => {
    const identity = boundRouteIdentity;
    if (!openTrip || !identity) return false;
    return identity.trip === true;
  };

  /**
   * Put the map back on the day it showed before the first trip.
   *
   * A day chosen before (`?d=`) is committed as any pick is. A bare
   * address bar meant today: today is committed silently and `?d=` is
   * removed, so a reload is bare again (`clear`).
   *
   * SNOW-1742: unless the trip is a recording and the reader changed the
   * day while it was open: the day they moved to stays. A planned trip
   * puts the earlier day back whatever the reader did.
   *
   * @returns {void}
   */
  const restoreTripDay = () => {
    const record = tripDayRecord;
    tripDayRecord = null;
    if (!record || (record.recorded && record.readerMoved)) return;
    if (record.date) {
      scrubTo(record.date);
      return;
    }
    const today = readTodayDateParam();
    if (today) scrubTo(today, { clear: true });
  };

  // SNOW-1742: a day committed while a recording is open, other than the
  // one it moved to, is the reader's: closing keeps it. Recordings only.
  document.addEventListener('snowdesk:date-changed', (event) => {
    const record = tripDayRecord;
    if (!record || !record.movedTo || !record.recorded) return;
    const date = (event && event.detail && event.detail.date) || null;
    if (date !== record.movedTo) record.readerMoved = true;
  });

  /**
   * The reader has left the trip (SNOW-1579): its panel closed, or another
   * route or object took its place.
   *
   * The trip's drawn line comes off the map, with the collection a
   * basemap swap would draw it again from, and its line at rest comes
   * back in its flat look (SNOW-1731). The date row goes back to the day
   * before the first trip, when opening one moved it.
   *
   * @returns {void}
   */
  const clearTripRoute = () => {
    if (!openTrip) return;
    openTrip = null;
    removeTripRouteLayers();
    tripRouteGeojsonCache = null;
    tripRouteFetchUrl = null;
    applyLineFilters();
    syncRouteLegLegend();
    restoreTripDay();
  };

  // Losing the trip's selection, whichever way it happens.
  //
  //   - THE PANEL CLOSED: its ×, Escape, a tap on the map — the panel
  //     going from open to closed. Not the panel's Add observation, which
  //     closes it for the placing and opens it again on the way back
  //     (route_rail.js `returning`, then `snowdesk:trip-panel-return` →
  //     refreshTripRoute); and not a second close of a panel already
  //     closed, which is how the round trip stays whole.
  //   - ANOTHER ROUTE OR OBJECT REPLACED IT in the one object sheet. The
  //     panel announces this from inside its open, before the map has
  //     bound the new route (bindRouteCursor), so it is judged a microtask
  //     later, against what was bound.
  let tripRailWasOpen = false;
  document.addEventListener('snowdesk:route-rail-changed', (event) => {
    const rail = window.pwaRouteRail;
    const isOpen = !!(rail && rail.isOpen());
    const wasOpen = tripRailWasOpen;
    tripRailWasOpen = isOpen;
    if (!openTrip || tripReplacing) return;
    if (!isOpen) {
      if (!wasOpen || (event && event.detail && event.detail.returning)) return;
      clearTripRoute();
      return;
    }
    queueMicrotask(() => {
      if (!openTrip || tripReplacing || !rail.isOpen()) return;
      if (!tripStillSelected()) clearTripRoute();
    });
  });

  /**
   * Draw the trip's own line and open its panel, framed as a route is
   * unless the reader tapped a line already in view (SNOW-1731).
   *
   * @param {Object} collection The trips endpoint's FeatureCollection.
   * @param {Object} route Its route Feature.
   * @param {string} url Where it was read from (refreshTripRoute).
   * @param {boolean} frame Whether to frame the line.
   * @returns {void}
   */
  const drawTripLine = (collection, route, url, frame) => {
    installTripRouteLayers(collection);
    tripRouteFetchUrl = url;
    // SNOW-1731: its line at rest gives way to the layers just drawn.
    applyLineFilters();
    syncRouteLegLegend();
    // Opened first: the fit measures the panel it has to clear.
    if (tripSheetOpeners) tripSheetOpeners.trip();
    if (frame) frameRouteLine(parseRouteProperty(route.properties.bounds));
  };

  /**
   * Show one trip on the map, on its day, with its panel open.
   *
   * The arrival's whole effect (openTripDeepLink), and what a Trips row in
   * Saved asks for through window.pwaTripOpener, with no page load. A trip
   * already drawn is taken off first, so the map shows one trip at a time.
   *
   * THE TRIP'S PANEL OPENS (Hugo, 2026-11-25): the panel a tap on the line
   * opens (map.js's activateTripRoute), with its menu, its Trip notes and
   * Open the trip. One object sheet at a time (interaction principle 7).
   *
   * DRAWN LIKE A SELECTED ROUTE (SNOW-1579). The line is the trip's own
   * layers, lit as a selection (selectRoute via activateTripRoute), and
   * its line at rest is filtered out meanwhile. SNOW-1731 dropped the
   * substitution of the viewer's saved route (`saved_route_uuid`): the
   * trip's own line is always the one selected.
   *
   * ON THE TRIP'S DAY (SNOW-1579), unless `moveDate` is false: a tap on the
   * trip's line or its row in Saved → Routes leaves the day where it is
   * (SNOW-1731). `trip_date` is committed to the date row silently, so it
   * is not written to `?d=`, whether or not the map has data for it. The
   * first trip opened records the day before it (`tripDayRecord`), which
   * losing the trip restores.
   *
   * FRAMED AS A ROUTE IS (frameRouteLine), unless `frame` is false: clear
   * of the search pill, the map's controls and the open panel.
   *
   * @param {string} url The trip's geojson endpoint.
   * @param {{moveDate?: boolean, frame?: boolean}} [options] Both true by
   *   default, as `?trip=` and Trips → View on the map want them.
   * @returns {Promise<boolean>} False when the trip could not be read;
   *   true when it was drawn, or when a later request superseded it.
   */
  const showTripRoute = async (url, { moveDate = true, frame = true } = {}) => {
    // Only the latest request may draw: on a slow connection an earlier
    // trip's answer (a second pick from Saved, or a ?trip= arrival still
    // loading) must not land over the one picked last.
    const generation = ++tripShowGeneration;
    let collection = null;
    try {
      const response = await fetch(url, { credentials: 'same-origin' });
      if (!response.ok) return false;
      collection = await response.json();
    } catch (err) {
      return false;
    }
    // Superseded: not a failure to report (no toast), just not drawn.
    if (generation !== tripShowGeneration) return true;

    const features = (collection && collection.features) || [];
    const route = features.find(
      (f) => f && f.properties && f.properties.kind === 'route',
    );
    if (!route) return false;
    const props = route.properties;

    tripReplacing = true;
    try {
      // Another trip's panel would be about the line just taken down.
      const rail = window.pwaRouteRail;
      if (rail && rail.isOpen && rail.isOpen()
        && ((routeCursorTarget && routeCursorTarget.trip) || tripStillSelected())) {
        rail.close();
      }
      removeTripRouteLayers();
      tripRouteGeojsonCache = null;
      tripRouteFetchUrl = null;
      openTrip = { uuid: props.trip_uuid ? String(props.trip_uuid) : null };
      if (moveDate && typeof props.trip_date === 'string' && DATE_KEY_RE.test(props.trip_date)) {
        if (!tripDayRecord) tripDayRecord = { date: readUrlDateParam() };
        tripDayRecord.movedTo = props.trip_date;
        tripDayRecord.recorded = props.recorded === true;
        tripDayRecord.readerMoved = false;
        scrubTo(props.trip_date, { silent: true });
      }
      drawTripLine(collection, route, url, frame);
    } finally {
      tripReplacing = false;
    }
    return true;
  };

  // SNOW-1290: the "On the ground" layer. A field report is a pin in its
  // family's colour carrying its family's mark — a crack for warning signs,
  // a snowflake for the snow surface, two figures for the trail — and its
  // state says how fresh it is: LIVE (made today: solid, with a halo and its
  // age beside it), RECENT (the three days before: a hollow ring) or DAY
  // (the one day a scrubbed map shows: solid, no halo, no age). The states
  // and the window are community_reports_core.js's (Vitest-covered); what
  // is here needs a real MapLibre map. Replaced SNOW-472's amber flag and
  // SNOW-419's 48-hour fade. Read
  // docs/decisions/an-observation-is-live-today-and-recent-for-three-days.md.

  // One SDF image per family, so `icon-color` can paint the mark white on
  // a solid pin and in the family colour inside a hollow one.
  const COMMUNITY_REPORT_GLYPH_PREFIX = 'community-report-glyph-';

  // The raw payload as last fetched for the map's day — kept pristine
  // (never stamped) so a date change or a basemap swap can re-stamp it
  // without a refetch.
  let communityReportsPayload = null;
  // Today's live-and-recent payload, held apart from the above: a scrub to
  // a past day replaces ``communityReportsPayload`` with that day's answer,
  // and if the network drops before the map comes back to today, the
  // re-stamp on the way back has to have today's window to draw from.
  let communityReportsToday = null;

  // The payload the day on screen re-stamps: today's own when the map is
  // on today and holds it, else whatever was last fetched.
  const communityReportsForDay = () => {
    const today = readTodayDateParam();
    const onToday = !currentDisplayedDate || currentDisplayedDate === today;
    return (onToday && communityReportsToday) || communityReportsPayload;
  };

  // Stamp a payload with each report's state against the day on screen.
  const stampCommunityReports = (payload) => window.pwaCommunityReportsCore.withStates(
    payload, currentDisplayedDate, readTodayDateParam(), Date.now(),
  );

  // Draw one family's mark on an offscreen canvas and hand MapLibre its
  // alpha mask. Stroked, like the template partial it copies
  // (includes/_icon_observation_family.html), with Path2D so the build is
  // synchronous: an async decode would let `addLayer` run before the image
  // id exists. The backing store is scaled by `pixelRatio` so the mask
  // stays sharp on a HiDPI screen.
  const buildCommunityReportGlyphImageData = (family, pixelRatio) => {
    const size = 24;
    const canvas = document.createElement('canvas');
    canvas.width = size * pixelRatio;
    canvas.height = size * pixelRatio;
    const ctx = canvas.getContext('2d');
    ctx.scale(pixelRatio, pixelRatio);
    ctx.strokeStyle = '#000000';
    ctx.lineWidth = 2.4;
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';
    for (const d of window.pwaCommunityReportsCore.FAMILY_PATHS[family]) {
      ctx.stroke(new Path2D(d));
    }
    return ctx.getImageData(0, 0, canvas.width, canvas.height);
  };

  // A paint expression: the report's family colour.
  const communityFamilyColour = () => {
    const colours = window.pwaCommunityReportsCore.FAMILY_COLOURS;
    return ['match', ['get', 'family'],
      'SURFACE', colours.SURFACE,
      'TRAIL', colours.TRAIL,
      colours.WARNING,
    ];
  };

  // SNOW-1480: a paint expression — the report's colour: blue
  // (MINE_COLOUR, --color-accent) for the reader's own, which the server
  // marks `mine`, else its family's. A payload read back from the offline
  // cache carries no `mine` (withoutMine), so every pin there reads as
  // someone else's. Clusters keep the family colours: a cluster is many
  // people's reports.
  const communityReportColour = () => ['case',
    ['boolean', ['get', 'mine'], false], window.pwaCommunityReportsCore.MINE_COLOUR,
    communityFamilyColour(),
  ];

  // SNOW-419: install the community-reports (shared, anonymised) overlay.
  // The source is clustered (`cluster: true`) so a busy valley does not
  // paint as an unreadable pile at low zoom. A cluster takes the colour of
  // the most serious family inside it (SNOW-1290, via clusterProperties):
  // a warning sign anywhere in a cluster is not averaged away.
  // Idempotent — early-returns if the source already exists, so the
  // styledata re-install handler can call this safely on every basemap
  // swap. The images are registered here too, guarded by `hasImage`
  // (addImage throws on a duplicate id): `map.setStyle()` wipes them with
  // the sources and layers, and this is the function re-run on every
  // fresh style.
  const installCommunityReportsLayer = (geojson) => {
    if (!geojson || map.getSource('community-reports')) return;
    const core = window.pwaCommunityReportsCore;
    const pixelRatio = window.devicePixelRatio || 1;
    for (const family of core.FAMILIES) {
      const id = COMMUNITY_REPORT_GLYPH_PREFIX + family;
      if (!map.hasImage(id)) {
        map.addImage(id, buildCommunityReportGlyphImageData(family, pixelRatio), { sdf: true, pixelRatio });
      }
    }
    const visibility = overlayDrawn('community_reports') ? 'visible' : 'none';
    // Every pin layer paints in the report's colour — blue for the
    // reader's own (SNOW-1480): a solid pin is filled with it under a white
    // mark, a recent ring is stroked with it round a mark drawn in it, and
    // a live pin's halo and age take it too.
    const reportColour = communityReportColour();
    map.addSource('community-reports', {
      type: 'geojson',
      data: geojson,
      cluster: true,
      clusterRadius: 50,
      clusterMaxZoom: 11,
      clusterProperties: {
        warning: ['+', ['case', ['==', ['get', 'family'], 'WARNING'], 1, 0]],
        surface: ['+', ['case', ['==', ['get', 'family'], 'SURFACE'], 1, 0]],
      },
    });
    map.addLayer({
      id: 'community-reports-clusters',
      type: 'circle',
      source: 'community-reports',
      filter: ['has', 'point_count'],
      layout: { visibility },
      paint: {
        'circle-color': ['case',
          ['>', ['get', 'warning'], 0], core.FAMILY_COLOURS.WARNING,
          ['>', ['get', 'surface'], 0], core.FAMILY_COLOURS.SURFACE,
          core.FAMILY_COLOURS.TRAIL,
        ],
        'circle-radius': [
          'step', ['get', 'point_count'],
          14, 5, 18, 20, 24,
        ],
        'circle-stroke-color': '#ffffff',
        'circle-stroke-width': 2,
      },
    });
    map.addLayer({
      id: 'community-reports-cluster-count',
      type: 'symbol',
      source: 'community-reports',
      filter: ['has', 'point_count'],
      layout: {
        visibility,
        'text-field': ['get', 'point_count_abbreviated'],
        'text-font': overlayTextFont,
        'text-size': 12,
      },
      paint: {
        'text-color': '#ffffff',
      },
    });
    // A live report's halo: today's pins announce themselves.
    map.addLayer({
      id: 'community-reports-halo',
      type: 'circle',
      source: 'community-reports',
      filter: ['all', ['!', ['has', 'point_count']], ['==', ['get', '_state'], 'live']],
      layout: { visibility },
      paint: {
        'circle-color': reportColour,
        'circle-radius': 18,
        'circle-opacity': 0.22,
      },
    });
    // The pin itself — and the layer a tap is dispatched on (activateMarker).
    map.addLayer({
      id: 'community-reports-point',
      type: 'circle',
      source: 'community-reports',
      filter: ['!', ['has', 'point_count']],
      layout: { visibility },
      paint: {
        'circle-radius': 12,
        'circle-color': ['case', ['==', ['get', '_state'], 'recent'], '#ffffff', reportColour],
        'circle-stroke-color': ['case', ['==', ['get', '_state'], 'recent'], reportColour, '#ffffff'],
        'circle-stroke-width': ['case', ['==', ['get', '_state'], 'recent'], 2.5, 2],
      },
    });
    map.addLayer({
      id: 'community-reports-glyph',
      type: 'symbol',
      source: 'community-reports',
      filter: ['!', ['has', 'point_count']],
      layout: {
        visibility,
        'icon-image': ['concat', COMMUNITY_REPORT_GLYPH_PREFIX, ['get', 'family']],
        'icon-size': 0.62,
        'icon-allow-overlap': true,
        'icon-ignore-placement': true,
      },
      paint: {
        'icon-color': ['case', ['==', ['get', '_state'], 'recent'], reportColour, '#ffffff'],
      },
    });
    // The age of a live report ("12m", "3h"), stamped at fetch and on every
    // re-stamp. Recent pins carry none: "yesterday" is what the ring says.
    map.addLayer({
      id: 'community-reports-age',
      type: 'symbol',
      source: 'community-reports',
      filter: ['all', ['!', ['has', 'point_count']], ['==', ['get', '_state'], 'live']],
      layout: {
        visibility,
        'text-field': ['get', '_age'],
        'text-font': overlayTextFont,
        'text-size': 11,
        'text-anchor': 'left',
        'text-offset': [1.5, 0],
        'text-allow-overlap': true,
      },
      paint: {
        'text-color': reportColour,
        'text-halo-color': '#ffffff',
        'text-halo-width': 1.5,
      },
    });
    raiseMarkerLayers();
    // SNOW-658 review: as for the favourites install above — the pins are
    // on the map only as of this line, and the roundel's overlay state reads
    // paint.
    announceOverlayVisibility();
  };

  // SNOW-1290: fetch the reports for the day on screen and draw them —
  // installing the layer on the first answer, re-pointing its source on
  // every later one. Today's answer (the bare URL, the live-and-recent
  // window) is the one the offline cache keeps; a past day's is drawn and
  // never cached. A response for a day the map has left while it was in
  // flight is not drawn: the fetch is re-asked for the day now on screen,
  // so a scrub that outruns the network still lands on the right pins.
  //
  // Resolves to whether fresh data was applied, like refreshPanelOverlay —
  // false is what sends the first load to the offline cache.
  const fetchCommunityReports = () => {
    if (!COMMUNITY_REPORTS_URL) return Promise.resolve(false);
    const core = window.pwaCommunityReportsCore;
    const dayAsked = () => {
      const today = readTodayDateParam();
      return currentDisplayedDate && currentDisplayedDate !== today ? currentDisplayedDate : null;
    };
    const day = dayAsked();
    const url = core.fetchUrl(COMMUNITY_REPORTS_URL, currentDisplayedDate, readTodayDateParam());
    return fetch(url)
      .then((r) => {
        if (!r.ok) throw new Error(`community reports: ${r.status}`);
        return r.json();
      })
      .then((data) => {
        if (!data || !Array.isArray(data.features)) return false;
        if (dayAsked() !== day) return fetchCommunityReports();
        if (day === null) {
          // SNOW-1480: the cache is principal-free, so it keeps no `mine`.
          window.pwaMapOverlayCache?.putOverlay('community_reports', core.withoutMine(data));
          communityReportsToday = data;
        }
        communityReportsPayload = data;
        communityReportsGeojsonCache = stampCommunityReports(data);
        const source = map.getSource('community-reports');
        if (source) source.setData(communityReportsGeojsonCache);
        else installCommunityReportsLayer(communityReportsGeojsonCache);
        return true;
      })
      .catch(() => false);
  };

  // ---------------------------------------------------------------------
  // SNOW-761: Weather overlay — one condition symbol per public Location,
  // captioned with the day's max temperature.
  // Everything pure about it — the code -> icon mapping, the label, the
  // date projection and the cluster-to-lowest collapse — lives in
  // map_weather_core.js (window.pwaWeatherCore) so it is Vitest-covered;
  // everything here needs a real MapLibre `map` and is glue only.
  // ---------------------------------------------------------------------

  // The raw, unprojected multi-day payload from WEATHER_URL (or its
  // offline-cached copy). Retained so a date change, a zoom change or a
  // basemap swap can re-derive what is drawn with no refetch — the payload
  // carries the whole forecast window, so re-projection is a pure in-memory
  // transform.
  let weatherGeojsonCache = null;

  // The weather icons are multi-path, image-shaded SVGs. Unlike the favourite
  // star and the community-report glyphs (single-colour Path2D drawings,
  // registered `sdf: true`), SDF discards colour and keeps only the alpha
  // mask, which cannot carry that — so these are rasterised full-colour via
  // an <img> decode. Decoded once per filename into this module-level
  // cache; every later map.addImage (including the re-register after a
  // basemap setStyle wipes registered images) is then synchronous from the
  // cache, preserving the "image id exists before addLayer references it"
  // invariant every other icon on this map relies on. Image ids ARE the
  // filenames, so the layer's `['get', 'icon']` reads the projected
  // property directly with no id-mapping table.
  // SNOW-791: the active icon set's directory, resolved server-side and
  // handed over on the map element, so the map and the server-rendered
  // weather partials can never disagree about which set is being shown.
  // Falls back to the built-in path if the attribute is absent.
  const WEATHER_ICON_BASE_URL =
    mapEl.dataset.weatherIconDir || '/static/icons/weather/snowdesk/';
  // Whether this set needs the canvas silhouette edge painted for it.
  const WEATHER_ICON_HALO = mapEl.dataset.weatherIconHalo !== 'false';
  // Logical (CSS-pixel) footprint of the decoded icon. 34 rather than
  // the 27 it was: at 27 the symbols were almost invisible on the pale
  // winter terrain and under the danger tint (Hugo, Dec 2026), and the
  // set's dark silhouette edge (bin/build-weather-icons) needs the room.
  const WEATHER_ICON_RASTER_SIZE = 34;
  // The icon viewBox, and the box its ink actually occupies inside it.
  // Measured off the rendered alpha channel, not read off the markup.
  //
  // The Yr set fills its box: the union alpha bbox across all thirteen
  // source drawings is x[0, 93] y[2, 100] in a 100-unit viewBox, so the
  // ink box IS the viewBox and the crop below is a no-op (SNOW-791). It is
  // kept rather than deleted because the numbers are a property of whichever
  // set is vendored, not of this code — the Meteocons set it was written for
  // left a uniform 16-unit transparent border on every side, and a future
  // set may too.
  const WEATHER_ICON_VIEWBOX = 100;
  const WEATHER_ICON_INK_ORIGIN = 0;
  const WEATHER_ICON_INK_BOX = 100;
  const weatherIconImageDataCache = new Map();

  // The weather label's type scale, in one place. The elevation mark is
  // drawn to match the caption, so a change to either of these that the
  // mark did not see would put them back out of step.
  const WEATHER_TEXT_SIZE = 13;
  const WEATHER_TEMP_SCALE = 1.2;
  const WEATHER_ELEV_SCALE = 0.95;

  // The elevation mark — a mountain silhouette drawn before the metre
  // value on the label's second line.
  //
  // It exists because "1300 m" beside a weather symbol on a map reads as a
  // DISTANCE. Nothing else in the label disambiguates it, and the one
  // surface where the number is unlabelled is the one where the wrong
  // reading is most plausible.
  //
  // Canvas rather than an SVG asset: it is two triangles at roughly 9px,
  // it must exist before the layer's `format` references it (a missing
  // image drops the whole symbol, not just that section), and a canvas
  // draw is synchronous where an SVG decode is not.
  //
  // Not SDF, so it cannot take `icon-color` — the fill below is the same
  // literal the layer's `text-color` uses, and the two have to be changed
  // together.
  // Sized off the caption it sits beside rather than by eye, so the two
  // cannot drift apart when either is retuned. `WEATHER_ELEV_SCALE` gives
  // the caption's font size; ~0.72 of a font size is where a digit's cap
  // sits, and the mark should stand exactly that tall — shorter and it
  // reads as a bullet, taller and it reads as a second glyph.
  const DIGIT_CAP_RATIO = 0.72;
  const ELEVATION_MARK_SIZE = Math.round(
    WEATHER_TEXT_SIZE * WEATHER_ELEV_SCALE * DIGIT_CAP_RATIO,
  );

  const buildElevationMark = () => {
    const ratio = window.devicePixelRatio || 1;
    const size = ELEVATION_MARK_SIZE * ratio;
    // ONE try/catch around the whole draw, not a check on the context.
    // `getContext('2d')` does not fail in one predictable way: it returns
    // null in a browser that refuses one, a partial stub under jsdom (an
    // object with no `beginPath`, so a truthiness guard passes and the
    // first call still throws), and a working context whose `getImageData`
    // throws once the canvas is tainted. Catching the operation covers all
    // three; testing the object covers whichever one was in mind.
    //
    // It matters because this runs inside installWeatherLayer between
    // addSource and addLayer: an escaping throw leaves an orphaned source
    // and no weather layer at all.
    try {
      const canvas = document.createElement('canvas');
      canvas.width = size;
      canvas.height = size;
      const ctx = canvas.getContext('2d');
      // A peak and a lower shoulder — one triangle reads as a "play"
      // arrow at this size, two read as terrain.
      //
      // FLUSH TO THE BOTTOM OF THE BOX. MapLibre pins an inline image's
      // bottom edge to the text baseline, so any gap left under the ink
      // becomes the mark floating above the digits beside it. `base` is
      // 1px short of the edge only so the fill's antialiasing is not
      // clipped.
      const base = size - ratio;
      ctx.fillStyle = '#1a1916';
      ctx.beginPath();
      ctx.moveTo(size * 0.02, base);
      ctx.lineTo(size * 0.40, 0);
      ctx.lineTo(size * 0.68, base);
      ctx.closePath();
      ctx.fill();
      ctx.beginPath();
      ctx.moveTo(size * 0.52, base);
      ctx.lineTo(size * 0.76, size * 0.38);
      ctx.lineTo(size * 0.98, base);
      ctx.closePath();
      ctx.fill();
      return { data: ctx.getImageData(0, 0, size, size), pixelRatio: ratio };
    } catch (_err) {
      return null;
    }
  };

  const ensureElevationMarkRegistered = () => {
    const id = window.pwaWeatherCore.ELEVATION_MARK_ID;
    if (map.hasImage(id)) return true;
    const mark = buildElevationMark();
    if (mark) {
      map.addImage(id, mark.data, { pixelRatio: mark.pixelRatio });
      return true;
    }
    // The mark could not be drawn. Register a 1x1 transparent image under
    // the same id anyway, because the label's `format` names it and
    // MapLibre drops the WHOLE symbol when a section's image is missing —
    // so the alternative to an invisible mark is no weather on the map at
    // all. The plain {width, height, data} form is deliberate: it is the
    // one addImage accepts without a canvas, which is exactly what is
    // unavailable when this branch is reached.
    map.addImage(id, { width: 1, height: 1, data: new Uint8Array(4) });
    return false;
  };
  // Decode one weather icon SVG into RGBA ImageData, memoised by filename.
  // Async by necessity (an Image decode has no synchronous equivalent) —
  // callers register the result with map.addImage themselves once it
  // resolves; see ensureWeatherIconsRegistered.
  const decodeWeatherIcon = (filename) => new Promise((resolve, reject) => {
    if (weatherIconImageDataCache.has(filename)) {
      resolve(weatherIconImageDataCache.get(filename));
      return;
    }
    const img = new Image();
    img.onload = () => {
      const pixelRatio = window.devicePixelRatio || 1;
      const canvas = document.createElement('canvas');
      canvas.width = WEATHER_ICON_RASTER_SIZE * pixelRatio;
      canvas.height = WEATHER_ICON_RASTER_SIZE * pixelRatio;
      const ctx = canvas.getContext('2d');
      // Crop the set's uniform transparent border before rasterising.
      //
      // A set that pads every drawing with the same border spends that
      // padding on nothing at symbol size — pushing the glyph away from the
      // temperature beside it, inflating the collision box it reserves
      // against its neighbours, and leaving the symbol small for the space
      // it took. The constants above say how much to take back, and the
      // Yr set makes them a no-op: its ink fills the viewBox, `inset` is
      // 0, and this draws the full box.
      //
      // The crop is the SAME for every icon on purpose. Cropping each one
      // to its own ink would scale `cloudy` up to fill the box a full sun
      // occupies, and the set encodes meaning in relative size — an
      // overcast day is not as loud as a clear one.
      const scale = canvas.width / WEATHER_ICON_INK_BOX;
      const inset = WEATHER_ICON_INK_ORIGIN * scale;
      const drawSymbol = () => {
        ctx.drawImage(
          img,
          -inset,
          -inset,
          WEATHER_ICON_VIEWBOX * scale,
          WEATHER_ICON_VIEWBOX * scale,
        );
      };
      // Outline the symbol before drawing it.
      //
      // The set draws cloud bodies in a pale grey with white highlights
      // (Yr's is `#dddddd`, 1.28:1 on white). That is legible on a dark
      // plate and invisible here:
      // the plate under it is --color-card at 92%, and the winter basemap
      // under THAT is near-white too, so a cloud's edge had nothing to
      // meet and the glyph dissolved into its own background.
      //
      // A zero-offset drop-shadow is a halo around the alpha channel, so
      // repeating it dilates a dark edge that follows the symbol's real
      // silhouette rather than boxing it. The unfiltered pass on top then
      // restores the interior, leaving the artist's colours untouched and
      // only the perimeter darkened.
      //
      // `ctx.filter` is unsupported in a few engines, where assignment is
      // a silent no-op — the icon then renders exactly as it did before
      // this block, which is the correct degradation.
      let imageData;
      // The try covers the DRAWING as well as the read-back. A 2D context
      // fails in more than one way — null in a browser that refuses one, a
      // partial stub with no `beginPath` under jsdom, a working context
      // whose `getImageData` throws on a tainted canvas — and the caller
      // handles a rejected decode by leaving that icon unregistered, which
      // is the right outcome for all of them.
      try {
        // SNOW-791: the edge is a blur, so a set that paints its own
        // silhouette is only softened by it — at this size that turns a
        // six-armed flake into a disc. Painted only for the sets that need
        // it, which the server names on the map element.
        if (WEATHER_ICON_HALO) {
          ctx.filter =
            'drop-shadow(0 0 ' + pixelRatio + 'px rgba(41, 45, 54, 0.85))';
          drawSymbol();
          drawSymbol();
          ctx.filter = 'none';
        }
        drawSymbol();
        imageData = ctx.getImageData(0, 0, canvas.width, canvas.height);
      } catch (err) {
        reject(err);
        return;
      }
      const entry = { data: imageData, pixelRatio };
      weatherIconImageDataCache.set(filename, entry);
      resolve(entry);
    };
    img.onerror = () => reject(new Error('weather icon decode failed: ' + filename));
    img.src = WEATHER_ICON_BASE_URL + filename;
  });

  // Decode + register every filename not already a registered MapLibre
  // image. Never rejects — one icon's decode failure (a malformed SVG, a
  // network hiccup) is logged and skipped rather than blocking every other
  // icon or the caller's `.then()`.
  const ensureWeatherIconsRegistered = (filenames) => Promise.all(
    filenames
      .filter((filename) => filename && !map.hasImage(filename))
      .map((filename) => decodeWeatherIcon(filename)
        .then(({ data, pixelRatio }) => {
          if (!map.hasImage(filename)) map.addImage(filename, data, { pixelRatio });
        })
        .catch((err) => {
          console.warn('[map] SNOW-761: weather icon decode failed', filename, err);
        })),
  );

  // Below this zoom the symbols are not drawn at all: a condition icon per
  // station across a whole country is a texture, not information.
  const WEATHER_MIN_ZOOM = 7;

  // Cluster half-width in degrees at WEATHER_MIN_ZOOM, halved for each zoom
  // level above it — the same doubling the viewport itself does, so the
  // radius is a roughly constant number of SCREEN pixels at every zoom.
  // Above WEATHER_DECLUTTER_MAX_ZOOM the stations no longer collide, so
  // collapsing is switched off entirely (a zero radius) and every station
  // draws.
  const WEATHER_CLUSTER_BASE_DEGREES = 0.55;
  const WEATHER_DECLUTTER_MAX_ZOOM = 11;

  // The cluster radius for the current camera. Read at projection time
  // rather than stored, so it can never disagree with the zoom on screen.
  const weatherClusterRadius = () => {
    const zoom = map.getZoom();
    if (zoom >= WEATHER_DECLUTTER_MAX_ZOOM) return 0;
    return WEATHER_CLUSTER_BASE_DEGREES / Math.pow(2, zoom - WEATHER_MIN_ZOOM);
  };

  // Collapse to the lowest station of each cluster, then project the day's
  // entry onto flat icon/label properties. Collapse FIRST: projecting every
  // station and discarding most of the work would be the same picture at
  // more cost, and — more importantly — the collapse must be decided on
  // elevation, which the projection does not carry.
  //
  // A null `currentDisplayedDate` — no day asked for — projects every
  // feature to `icon: ''`, which the layer's own filter drops, so the map
  // carries no weather symbols for a day the visitor never chose.
  //
  // Last, the stations that stand on a resort pin are flagged so the layer
  // sets their symbol beside the pin rather than over it. Only for the
  // resort pins actually drawn — the saved ones and the one asked for
  // (resortsDrawnNow, SNOW-1504): every other symbol centres on its own
  // point.
  const weatherDataForCurrentView = () => {
    const collapsed = window.pwaWeatherCore.collapseToLowest(
      weatherGeojsonCache, weatherClusterRadius(), currentDisplayedDate,
    );
    const projected = window.pwaWeatherCore.projectFeatureCollectionForDate(
      collapsed, currentDisplayedDate,
    );
    const resortsDrawn = !!map.getSource('resorts');
    return window.pwaWeatherCore.markResortPins(
      projected, resortsDrawn ? resortsDrawnNow(resortsGeojsonCache) : null,
    );
  };

  // Which call to ``refreshWeatherSourceData`` is the current one. The
  // recompute is async — it waits on an icon decode before it writes — so
  // two calls started by a rapid pan can settle in either order, and the
  // slower FIRST one would then paint the previous viewport's collapse over
  // the newer one. Every call takes the next number and only writes if it
  // is still holding it.
  let weatherRefreshToken = 0;

  // Recompute what is drawn from whatever is cached — no fetch.
  //
  // Three reasons to do nothing, all of them cheap and all of them checked
  // before the collapse, which walks every feature in the payload:
  //
  //   - the layer has not been installed yet;
  //   - the overlay is switched off, so both its layers are
  //     ``visibility: none`` and the result would be projected for nobody.
  //     A date changed or a pan made while it is off is picked up by the
  //     re-enable (see the ``snowdesk:overlay-load`` handler), which is the
  //     same stale-day fix the bulletin boundary takes there. Read from
  //     STORAGE rather than ``overlayState``, for the reason that handler
  //     gives: the picker writes the key on every click, while
  //     ``overlayState`` is only re-seeded from it at boot and after a
  //     basemap swap — and a toggle-OFF takes the picker's direct
  //     visibility path, which never reaches this module's copy at all;
  //   - the camera is below ``WEATHER_MIN_ZOOM``, which both layers carry as
  //     their own ``minzoom``, so nothing is drawn at this zoom either way.
  //     ``moveend`` fires on the way back up, which is what repaints it.
  const refreshWeatherSourceData = () => {
    if (!map.getSource('weather')) return;
    if (!readBoolStorage(OVERLAY_STORAGE_KEY.weather, overlayState.weather)) return;
    if (map.getZoom() < WEATHER_MIN_ZOOM) return;
    const token = ++weatherRefreshToken;
    const projected = weatherDataForCurrentView();
    ensureWeatherIconsRegistered(
      window.pwaWeatherCore.iconFilenamesForPayload(weatherGeojsonCache),
    ).then(() => {
      // A newer call has started since; its projection is the one that
      // matches what is on screen, so this one's is discarded.
      if (token !== weatherRefreshToken) return;
      const src = map.getSource('weather');
      // The style may have swapped mid-decode, taking the source with it.
      if (src) src.setData(projected);
    });
  };

  // SNOW-1196: the days the weather payload covers, for map_weather_window.js
  // to say so when the map is on a day outside them. The payload is the
  // forecast window, today onward — a past day has no symbol to draw, and
  // the layer used to go quiet without a word.
  window.pwaWeatherWindow = Object.freeze({
    isOn: () => readBoolStorage(OVERLAY_STORAGE_KEY.weather, overlayState.weather)
      && !modeSuppressed('weather'),
    dates: () => (weatherGeojsonCache ? window.pwaWeatherCore.forecastWindowDates(weatherGeojsonCache) : []),
  });

  // Install the Weather overlay. Idempotent, like installFavouritesLayer /
  // installCommunityReportsLayer — early-returns if the source already
  // exists, so the styledata re-install handler can call it safely on every
  // basemap swap.
  const installWeatherLayer = (geojson) => {
    if (!geojson || map.getSource('weather')) return;
    weatherGeojsonCache = geojson;
    // SNOW-1196: the window is known now; map_weather_window.js re-reads it.
    document.dispatchEvent(new CustomEvent('snowdesk:weather-window-loaded'));
    const projected = weatherDataForCurrentView();
    map.addSource('weather', { type: 'geojson', data: projected });
    // Before the layer: an unregistered image in a `format` expression
    // drops the entire symbol, not just its own section. This one is a
    // canvas draw with no decode, so unlike the condition glyphs there is
    // no window in which it is absent.
    ensureElevationMarkRegistered();

    map.addLayer({
      id: 'weather-point',
      type: 'symbol',
      source: 'weather',
      minzoom: WEATHER_MIN_ZOOM,
      // A feature with no entry for the current date projects to `icon: ''`
      // — filtered out entirely rather than drawing an empty symbol, so it
      // also never reserves a collision box.
      filter: ['!=', ['get', 'icon'], ''],
      layout: {
        visibility: overlayDrawn('weather') ? 'visible' : 'none',
        // TWO ROWS, and every part of both is inside `text-field`:
        //
        //     [WMO]  19°
        //     [mark] 1300 m
        //
        // The condition symbol was briefly an `icon-image` anchored beside
        // the label, to centre it on the temperature. That is not a row —
        // `icon-anchor` centres the symbol on the whole TEXT BLOCK, so
        // with a second line it lands between the two and the three parts
        // read as a triangle. An icon outside the text cannot sit on a
        // text row; only an inline `image` section can.
        //
        // The cost is that MapLibre shapes an inline image at
        // `ONE_EM - height * scale`, which pins its BOTTOM to the row's
        // baseline rather than centring it on the text. The symbol
        // therefore rides a little high against the digits, and that is
        // not tunable: padding under it in the raster only lifts it
        // further, padding above moves nothing, and this build has no
        // per-section `vertical-align` (the `verticalAlign` inside
        // maplibre-gl.min.js belongs to `text-anchor`/`icon-anchor`, not
        // to `format`). Sharing a baseline is what "same row" can mean
        // here.
        //
        // The station's ground elevation is `Location.elevation_m` — where
        // the reading is taken — NOT the freezing level, which is
        // `Weather.freezing_level_height` and has never been on the map.
        // Its mark is there because "1300 m" beside a weather symbol on a
        // map otherwise reads as a distance.
        //
        // `label_break` and `elev_mark` are separate feature properties
        // rather than literals because a `format` is fixed at style time:
        // a station with no resolved elevation contributes three empty
        // strings, not three omitted sections. Put the break inside the
        // value instead and that station renders a blank second row,
        // which shifts the whole label off the point it is labelling.
        // See formatElevationBreak in map_weather_core.js.
        'text-field': [
          'format',
          ['image', ['get', 'icon']], {},
          // The gap. Its own section because the raster's transparent
          // margin is cropped on purpose (see decodeWeatherIcon) and
          // re-adding some of it would undo that crop on one side only.
          ' ', {'font-scale': WEATHER_TEMP_SCALE},
          ['get', 'label_temp'], {'font-scale': WEATHER_TEMP_SCALE},
          ['get', 'label_break'], {},
          // A station on a resort pin leads its second row with the
          // resort's name (`Arolla ·`), and drops the mark; empty
          // everywhere else. See
          // markResortPins in map_weather_core.js.
          ['get', 'label_name'], {'font-scale': WEATHER_ELEV_SCALE},
          ['image', ['get', 'elev_mark']], {},
          // The mark's own gap. An inline image's advance is exactly its
          // width, so without this the digits start against its edge.
          // Full size rather than the caption's, because the space is
          // separating a glyph from a number and wants to read at least
          // as wide as the one on row 1.
          ' ', {},
          ['get', 'label_elev'], {'font-scale': WEATHER_ELEV_SCALE},
        ],
        'text-font': overlayTextFont,
        'text-size': WEATHER_TEXT_SIZE,
        // A station on a resort pin is the SAME point as the pin (the
        // village Location), so a centred symbol buries the pin, takes its
        // tap and knocks the resort's name out by collision. Those stations
        // set the symbol to the pin's right instead: one em clears the
        // largest pin (CORE at z12, 9.5 px + its 1.5 px stroke) at this
        // text size. See markResortPins in map_weather_core.js.
        'text-anchor': ['case', ['get', 'at_resort'], 'left', 'center'],
        // ...and set both rows flush to that left edge. Centred rows would
        // float the short temperature row away from the pin over the wider
        // `Arolla · 1984 m` beneath it.
        'text-justify': ['case', ['get', 'at_resort'], 'left', 'center'],
        'text-offset': [
          'case', ['get', 'at_resort'], ['literal', [1, 0]], ['literal', [0, 0]],
        ],
        'text-allow-overlap': false,
        'text-padding': 4,
        // Ems of text-size. It looks tight for two rows because it is
        // not the whole story: MapLibre
        // advances a row by `lineHeight * maxScale + imageOverhang`, where
        // the overhang is how far a tall inline image sticks out of its
        // line box (`r[1] * scale - ONE_EM * s` in the shaper). The 34px
        // symbol contributes most of that on its own, so the rows
        // are already held apart whatever this says — an earlier 1.66,
        // picked on the belief that this property was what kept the
        // symbol off row 2, was paying for the same clearance twice and
        // left a visible hole under the temperature.
        'text-line-height': 1.15,
      },
      paint: {
        // --color-text-1. The caption is the overlay's own content rather
        // than an annotation beside a pin, so it does not take
        // resorts-label's muted #5a5a5a: that is the right treatment for a
        // name sitting next to a solid pin and the wrong one for the only
        // figure the layer carries. On the pale winter basemap the muted
        // grey was close to unreadable.
        'text-color': '#1a1916',
        'text-halo-color': 'rgba(255,255,255,0.95)',
        'text-halo-width': 2.2,
      },
    });
    raiseMarkerLayers();
    // The icons referenced by `projected` are almost certainly not
    // registered yet on a first install. Until this resolves the layer
    // exists with no icons registered; MapLibre logs a warning and omits
    // the icon rather than throwing, so it is a brief "no icons yet" flash
    // rather than a broken layer.
    //
    // This write takes a turn in ``weatherRefreshToken`` like any refresh:
    // the resort pins can land while these icons are still decoding, and
    // their refresh projects the symbols beside the pins. Without the
    // token this slower first write would settle last and put the symbols
    // back over the pins.
    const token = ++weatherRefreshToken;
    ensureWeatherIconsRegistered(
      window.pwaWeatherCore.iconFilenamesForPayload(weatherGeojsonCache),
    ).then(() => {
      if (token !== weatherRefreshToken) return;
      const src = map.getSource('weather');
      if (src) src.setData(projected);
    });
    announceOverlayVisibility();
    // Rule 8: a re-installed layer is drawn at full strength; an open
    // symbol is lit again.
    if (openWeatherSheet) paintPointSelection();
  };

  // SNOW-978: the terrain filter — ground highlighted by aspect, slope angle
  // and elevation.
  //
  // The tiles carry FACTS, not colour: each pixel of a terrain-class tile
  // holds a height, an aspect octant and a 5° slope band (the contract is in
  // static/js/terrain_filter_core.js and in
  // docs/decisions/terrain-filter-is-class-tiles-filtered-on-device.md). So
  // the colour is made here, on the device, by a custom MapLibre protocol:
  //
  //   terrainfilter://{z}/{x}/{y}?v=<filter hash>
  //     → fetch the class tile (204 or an error: no tile)
  //     → decode it to pixels once, and keep it in a 64-tile LRU
  //     → paint it for the current filter (terrain_filter_core.paintTile)
  //     → hand MapLibre an ImageBitmap.
  //
  // A filter change only changes the hash: setTiles makes MapLibre ask for
  // every tile again, and each answer comes out of the LRU with no network.
  //
  // The class tiles are cached by the service worker like any basemap tile
  // when their origin is a registered basemap origin (tiles.snowdesk-data.info
  // already is), so ground viewed with the filter on stays filterable offline.
  // Nothing here fights or extends that.
  const TERRAIN_CORE = self.pwaTerrainFilterCore;
  const TERRAIN_SOURCE_ID = 'terrain-filter';
  // The class tiles' credit, one string for both layers painted from them
  // (the terrain filter and the bulletin's terrain), so
  // updateMapAttribution's exact-string union shows it once. It names the
  // DATASET, not just the publisher: two of the basemaps are also swisstopo
  // and contribute a bare "© swisstopo", and a matching credit here would
  // merge into theirs and credit nothing; swisstopo's terms oblige us to
  // name the source. SNOW-1459: beyond Switzerland the tiles are cut from
  // our Mapterhorn copy, so it credits Mapterhorn too, in the words the 3D
  // elevation's credit uses. /colophon/ carries the longer form, with the
  // national surveys Mapterhorn carries.
  const TERRAIN_CLASS_ATTRIBUTION =
    '<a href="https://www.swisstopo.admin.ch/" target="_blank" rel="noopener">'
    + 'swisstopo — swissALTI3D</a>'
    + ' · <a href="https://mapterhorn.com/attribution" target="_blank" rel="noopener">© Mapterhorn</a>';
  const TERRAIN_LAYER_ID = 'terrain-filter-raster';
  // How long a burst of filter edits waits before the repaint. Each repaint
  // re-requests every visible tile, so a reader clicking through four
  // aspects should cost one.
  const TERRAIN_REPAINT_DELAY_MS = 150;
  const TERRAIN_CLASS_CACHE_TILES = 64;

  let terrainFilter = TERRAIN_FILTER_ELIGIBLE && TERRAIN_CORE
    ? TERRAIN_CORE.parseFilter(readStorage(TERRAIN_FILTER_STORAGE_KEY))
    : null;
  // SNOW-1073: the classifier and the palette follow the filter's mode —
  // 'match' tints matching ground, 'slope' colours it by slope class (the
  // map's slope layer, which replaced swisstopo's raster). Reassigned
  // together by setFilter, so a tile is never painted with one mode's
  // indices and the other's colours.
  let terrainClassify = terrainFilter ? TERRAIN_CORE.createClassifier(terrainFilter) : null;
  let terrainPalette = terrainFilter ? TERRAIN_CORE.paletteFor(terrainFilter) : null;
  const terrainClassCache = TERRAIN_FILTER_ELIGIBLE && TERRAIN_CORE
    ? TERRAIN_CORE.createTileCache(TERRAIN_CLASS_CACHE_TILES)
    : null;
  // SNOW-1749: "Sync with bulletin", the phone's Terrain panel. The filter
  // with its aspects and heights set by each region's bulletin: the same
  // layer and colours, painted by terrain_sync_core.js from the day the
  // problem-terrain layer holds. Its switch is only where the phone's bar
  // is, so it works only there (terrainSynced).
  const TERRAIN_SYNC_CORE = self.pwaTerrainSyncCore;
  let terrainSync = readBoolStorage(TERRAIN_SYNC_STORAGE_KEY, false);
  // The Terrain panel is open, and its date line needs the day.
  let terrainDayWatched = false;
  let terrainSyncHere = null;
  let terrainProtocolRegistered = false;
  let terrainRepaintTimer = null;
  let terrainAvailability = null;

  /**
   * Whether the filter's own raster draws: switched on, and not held by
   * the mode (SNOW-1421; since SNOW-1586 no setting holds it).
   *
   * @returns {boolean}
   */
  const terrainFilterRasterShown = () => overlayDrawn('terrain_filter');

  /**
   * Whether this page can sync: the phone's bar is drawn, and the bulletin's
   * terrain can be read.
   *
   * @returns {boolean}
   */
  const terrainSyncOffered = () =>
    BULLETIN_TERRAIN_ELIGIBLE && !!TERRAIN_SYNC_CORE && !!self.pwaPhoneTabsCore?.inGate();

  /**
   * Whether the bulletin sets the filter. A choice stored in the app holds
   * nowhere else: with no switch to turn it off, it has no effect.
   *
   * @returns {boolean}
   */
  const terrainSynced = () => terrainSync && terrainSyncOffered();

  /**
   * How the bulletin's day stands for sync.
   *
   * @returns {'loading'|'ready'|'failed'}
   */
  const terrainSyncStatus = () => {
    if (bulletinTerrainDay) return 'ready';
    return !currentDisplayedDate || bulletinTerrainFailed === currentDisplayedDate
      ? 'failed'
      : 'loading';
  };

  /**
   * Whether the region in the middle of the map has a bulletin for the day;
   * null while the day is not held.
   *
   * @returns {boolean|null}
   */
  const bulletinAtCentre = () => {
    if (!bulletinTerrainDay || !TERRAIN_SYNC_CORE) return null;
    const centre = map.getCenter();
    return !!TERRAIN_SYNC_CORE.regionAt(bulletinTerrainDay.regions, centre.lng, centre.lat);
  };

  /**
   * The filter layer's tiles for what it paints now: the reader's filter,
   * or the bulletin's day.
   *
   * @returns {string}
   */
  const terrainFilterTileUrl = () => TERRAIN_CORE.protocolTileUrl(
    terrainSynced()
      ? TERRAIN_SYNC_CORE.syncHash(terrainSyncStatus(), bulletinTerrainDay, terrainFilter.mode)
      : TERRAIN_CORE.filterHash(terrainFilter),
  );

  /**
   * The classifier for one of the filter's tiles.
   *
   * @param {{z: number, x: number, y: number}} tile
   * @returns {Function}
   */
  const terrainClassifierFor = (tile) => {
    if (!terrainSynced()) return terrainClassify;
    const mode = terrainFilter.mode;
    const status = terrainSyncStatus();
    if (status === 'loading') return TERRAIN_SYNC_CORE.emptyClassifier();
    if (status === 'failed') return TERRAIN_SYNC_CORE.tileClassifier([], null, mode);
    const { hits, index } = bulletinTerrainAt(bulletinTerrainDay, tile);
    return TERRAIN_SYNC_CORE.tileClassifier(
      hits.map((r) => TERRAIN_SYNC_CORE.regionClassifier(r.rules, mode)), index, mode,
    );
  };

  /**
   * Keep the problem-terrain raster above Steep terrain's (SNOW-1586).
   * Behind the map_modes flag the two draw together, and problem terrain,
   * the day's subset of steep terrain, has to win where they overlap. Each
   * install places its own layer by its own ``beforeId`` (the filter under
   * ``regions-fill``, the slopes under ``regions-line``), which leaves them
   * in order whenever the regions are installed first; this puts the
   * filter back under the slopes on any path that did not (a boot or a
   * style reload that installs them the other way round, the repaint
   * fallback that re-adds the filter). The slopes keep their own place.
   * Called from both installs; it reads layer ids only, so it is safe
   * before either exists.
   *
   * @returns {void}
   */
  const keepBulletinTerrainAboveFilter = () => {
    if (!map.getLayer(TERRAIN_LAYER_ID) || !map.getLayer(BULLETIN_TERRAIN_LAYER_ID)) return;
    const order = typeof map.getLayersOrder === 'function'
      ? map.getLayersOrder()
      : ((map.getStyle() || {}).layers || []).map((layer) => layer.id);
    const filterAt = order.indexOf(TERRAIN_LAYER_ID);
    const slopesAt = order.indexOf(BULLETIN_TERRAIN_LAYER_ID);
    if (filterAt === -1 || slopesAt === -1 || filterAt < slopesAt) return;
    map.moveLayer(TERRAIN_LAYER_ID, BULLETIN_TERRAIN_LAYER_ID);
  };

  /**
   * A 2D canvas of one tile's size — an OffscreenCanvas where the browser
   * has one, a detached <canvas> where it does not.
   *
   * @param {number} size Edge in pixels.
   * @returns {OffscreenCanvas|HTMLCanvasElement}
   */
  const terrainCanvas = (size) => {
    if (typeof OffscreenCanvas === 'function') return new OffscreenCanvas(size, size);
    const canvas = document.createElement('canvas');
    canvas.width = size;
    canvas.height = size;
    return canvas;
  };

  /**
   * Decode a terrain tile's PNG, the class tiles' or the 40 m figures', to
   * its raw pixels.
   *
   * `premultiplyAlpha: 'none'` and `colorSpaceConversion: 'none'` are the
   * whole point: these bytes are numbers, not colours, and a browser that
   * colour-managed them would move every height and every octant. The
   * tiles are opaque, so premultiplication would be a no-op anyway — the
   * colour-space flag is the one that matters.
   *
   * @param {Blob} blob The PNG.
   * @returns {Promise<Uint8ClampedArray>}
   */
  const decodeTerrainTile = async (blob) => {
    const size = TERRAIN_CORE.TILE_SIZE;
    const bitmap = await createImageBitmap(blob, {
      premultiplyAlpha: 'none',
      colorSpaceConversion: 'none',
    });
    const canvas = terrainCanvas(size);
    const ctx = canvas.getContext('2d', { willReadFrequently: true });
    ctx.drawImage(bitmap, 0, 0);
    if (typeof bitmap.close === 'function') bitmap.close();
    return ctx.getImageData(0, 0, size, size).data;
  };

  /**
   * The class pixels for one tile, or null where there is nothing to draw.
   *
   * Only a real 204 INSIDE the coverage outline (tileInCoverage, SNOW-1459)
   * means the survey has no data there — ground only the 30 m global model
   * covers, never to be read as gentle ground — so only that becomes a
   * whole tile of no-data pixels (hatched); a 204 outside the outline is
   * simply nothing. Both are cached like any tile.
   *
   * A failed request — a network error, or any non-OK status other than
   * 204 — says nothing about the ground, so it draws NOTHING (null, painted
   * transparent) rather than the hatch, which would claim the survey has no
   * data where the request merely failed. It is not cached, so the next
   * pass over that tile tries again. An abort is re-thrown: MapLibre
   * cancelled the tile and expects the rejection.
   *
   * @param {{z: number, x: number, y: number}} tile
   * @param {AbortSignal} signal
   * @returns {Promise<Uint8ClampedArray|null>}
   */
  const loadTerrainClassTile = async (tile, signal) => {
    const key = `${tile.z}/${tile.x}/${tile.y}`;
    const cached = terrainClassCache.get(key);
    if (cached !== undefined) return cached;
    let response;
    try {
      response = await fetch(
        TERRAIN_CORE.tileUrl(TERRAIN_CLASS_TILE_URL, tile.z, tile.x, tile.y),
        { signal, credentials: 'omit' },
      );
    } catch (err) {
      if (signal.aborted) throw err;
      return null;
    }
    if (response.status === 204) {
      const empty = TERRAIN_CORE.tileInCoverage(tile.z, tile.x, tile.y)
        ? TERRAIN_CORE.noDataTile()
        : null;
      terrainClassCache.set(key, empty);
      return empty;
    }
    if (!response.ok) return null;
    const pixels = await decodeTerrainTile(await response.blob());
    terrainClassCache.set(key, pixels);
    return pixels;
  };

  /**
   * MapLibre's handler for `terrainfilter://` — never resolves without an
   * image: in 4.7.1 a falsy `data` leaves the tile pending forever, so
   * "nothing here" is a transparent bitmap rather than an empty answer.
   *
   * @param {{url: string}} params
   * @param {AbortController} abortController
   * @returns {Promise<{data: ImageBitmap}>}
   */
  const terrainFilterProtocol = async (params, abortController) => {
    const tile = TERRAIN_CORE.parseProtocolUrl(params.url);
    if (!tile) throw new Error(`terrain filter: not a tile url: ${params.url}`);
    const pixels = await loadTerrainClassTile(tile, abortController.signal);
    const size = TERRAIN_CORE.TILE_SIZE;
    const out = new Uint8ClampedArray(size * size * 4);
    if (pixels) {
      TERRAIN_CORE.paintTile(pixels, out, terrainClassifierFor(tile), terrainPalette, tile);
    }
    return { data: await createImageBitmap(new ImageData(out, size, size)) };
  };

  /**
   * Register the protocol once, lazily — only an eligible page with a
   * MapLibre that has `addProtocol` ever does (the Vitest harness stubs
   * maplibregl without it).
   *
   * @returns {boolean} Whether the protocol is available.
   */
  const ensureTerrainFilterProtocol = () => {
    if (terrainProtocolRegistered) return true;
    if (typeof maplibregl === 'undefined' || typeof maplibregl.addProtocol !== 'function') {
      return false;
    }
    maplibregl.addProtocol(TERRAIN_CORE.PROTOCOL, terrainFilterProtocol);
    terrainProtocolRegistered = true;
    return true;
  };

  /**
   * Where the filter can show anything, for the sheet's availability line.
   *
   * @returns {'ok'|'zoom-in'|'out-of-coverage'}
   */
  const currentTerrainAvailability = () => {
    const centre = map.getCenter();
    return TERRAIN_CORE.availability({ zoom: map.getZoom(), lng: centre.lng, lat: centre.lat });
  };

  /**
   * Tell the sheet, the menu row and the legend the filter's state moved.
   *
   * @returns {void}
   */
  const announceTerrainFilter = () => {
    document.dispatchEvent(new CustomEvent('snowdesk:terrain-filter-changed', {
      detail: {
        enabled: !!overlayState.terrain_filter,
        filter: TERRAIN_CORE.normaliseFilter(terrainFilter),
        availability: terrainAvailability,
        synced: terrainSynced(),
      },
    }));
  };

  // ==== Ski touring: SAC's summits and tours ====
  //
  // SNOW-1285: two layers under the layers menu's "SAC ski touring" row, each
  // with its own switch, both drawn by ski_tours.js and both tappable at
  // every zoom they are drawn at. swisstopo's raster of its whole network
  // (ch.swisstopo-karto.skitouren) is gone from the map: it drew lines
  // nothing could tap. Draw mode still draws that network, as the vector
  // shadow it snaps to (route_draw.js). Behind the route_drawing flag
  // (data-ski-routes-eligible). Inside Switzerland only, since that is
  // where the tours are.
  //
  // The zoom the layers are drawn from: the whole set loads at once below
  // ski_tours_core.MINZOOM, the view's own detail from it.
  const SKI_TOURING_MINZOOM = 9;

  /**
   * One part's switch: on unless the reader switched it off, and never for
   * an ineligible page, which has no row to switch.
   *
   * @param {'ski_tours'|'ski_summits'} key
   * @returns {boolean}
   */
  const readSkiTouringPart = (key) =>
    SKI_ROUTES_ELIGIBLE && readBoolStorage(OVERLAY_STORAGE_KEY[key], true);

  /**
   * Show or hide each part's layers as its switch says, and hidden while
   * the mode holds them (SNOW-1421; since SNOW-1586 no setting does).
   *
   * @returns {void}
   */
  const applySkiTouringVisibility = () => {
    for (const key of /** @type {const} */ (['ski_tours', 'ski_summits'])) {
      const on = readSkiTouringPart(key) && !modeSuppressed(key);
      for (const id of OVERLAY_LAYERS[key]) {
        if (map.getLayer(id)) map.setLayoutProperty(id, 'visibility', on ? 'visible' : 'none');
      }
    }
  };

  /**
   * The bridge the layers menu switches one part through
   * (map_basemap_picker.js OVERLAY_BRIDGES), as it does favourites'.
   *
   * @param {'ski_tours'|'ski_summits'} key
   */
  const skiTouringPart = (key) => {
    const set = (on) => {
      if (!SKI_ROUTES_ELIGIBLE) return;
      writeStorage(OVERLAY_STORAGE_KEY[key], String(on));
      overlayState[key] = on;
      applySkiTouringVisibility();
      announceOverlayVisibility();
    };
    return Object.freeze({
      show: () => set(true),
      hide: () => set(false),
      isEnabled: () => readSkiTouringPart(key),
    });
  };

  window.pwaSkiRoutes = Object.freeze({
    /** The tours' switch. */
    tours: skiTouringPart('ski_tours'),
    /** The summits' switch. */
    summits: skiTouringPart('ski_summits'),
    /**
     * Turn both parts on, as the layers menu's master would: "Find a route"
     * (SNOW-1278).
     *
     * @returns {void}
     */
    show() {
      if (!SKI_ROUTES_ELIGIBLE) return;
      for (const key of ['ski_tours', 'ski_summits']) {
        writeStorage(OVERLAY_STORAGE_KEY[key], 'true');
        overlayState[key] = true;
      }
      applySkiTouringVisibility();
      announceOverlayVisibility();
    },
    /** @returns {boolean} Whether either part is switched on. */
    isShown: () => readSkiTouringPart('ski_tours') || readSkiTouringPart('ski_summits'),
    /**
     * @param {'ski_tours'|'ski_summits'} key
     * @returns {boolean} Whether that part is switched on.
     */
    isPartShown: (key) => readSkiTouringPart(key),
    /** @returns {boolean} Whether this page has the layers at all. */
    isEligible: () => SKI_ROUTES_ELIGIBLE,
    /** @returns {Array<string>} The font stack the map's own overlay labels use. */
    textFont: () => overlayTextFont,
    /** The zoom both parts are drawn from. */
    MINZOOM: SKI_TOURING_MINZOOM,
  });

  /**
   * Install the terrain filter's raster source and layer, hidden unless the
   * filter is on.
   *
   * Idempotent — early-returns when the source is already present, so the
   * styledata re-install handler can call it on every basemap swap. It is
   * installed eagerly, unlike the opt-in overlays that lazy-load on first
   * toggle-on: a layer at `visibility: none` requests no tiles, so the
   * hidden layer costs one source entry and no network.
   *
   * @returns {void}
   */
  const installTerrainFilterLayer = () => {
    if (!TERRAIN_FILTER_ELIGIBLE || !TERRAIN_CORE) return;
    if (map.getSource(TERRAIN_SOURCE_ID)) return;
    if (!ensureTerrainFilterProtocol()) return;

    map.addSource(TERRAIN_SOURCE_ID, {
      type: 'raster',
      tiles: [terrainFilterTileUrl()],
      tileSize: TERRAIN_CORE.TILE_SIZE,
      // The tiles exist at z12–14 only; above 14 MapLibre overzooms the z14
      // tile, which for a nearest-sampled raster of facts is exact.
      minzoom: TERRAIN_CORE.MIN_ZOOM,
      maxzoom: TERRAIN_CORE.MAX_ZOOM,
      // The outline's bbox (SNOW-1459); a tile inside it but outside the
      // outline answers 204 and paints nothing (loadTerrainClassTile).
      bounds: TERRAIN_CORE.COVERAGE_BOUNDS,
      // The slope layer (SNOW-1073) is derived from this same model, so
      // this one credit covers both modes.
      attribution: TERRAIN_CLASS_ATTRIBUTION,
    });

    // Under the choropleth, so the danger ratings stay readable on top of
    // it and the SNOW-656 fill-strength control does the "am I reading
    // danger or terrain" trade-off. `beforeId` rather than insertion order
    // because the two install paths run in opposite orders: at boot this
    // runs before installRegionsLayers, and on a basemap swap the styledata
    // handler reinstalls the regions first.
    const beforeId = map.getLayer('regions-fill') ? 'regions-fill' : undefined;
    map.addLayer(
      {
        id: TERRAIN_LAYER_ID,
        type: 'raster',
        source: TERRAIN_SOURCE_ID,
        // The source's minzoom alone does not set where this draws: its
        // tiles are 256 px, so MapLibre asks for z12 tiles one map zoom
        // early, and with zoom rounding the layer drew from about z10.5
        // while the zoom control's scale said 12. DRAW_MIN_ZOOM (z11) is
        // the one number both the layer and the scale (ZOOM_GATES) read.
        minzoom: TERRAIN_CORE.DRAW_MIN_ZOOM,
        layout: { visibility: terrainFilterRasterShown() ? 'visible' : 'none' },
        paint: {
          // The translucency is in the painted pixels (terrain_filter_core's
          // PALETTE), so the layer itself is fully opaque.
          'raster-opacity': 1,
          // NEAREST, not MapLibre's default linear: the painted pixels are
          // categorical — a tint or one of five slope classes — so
          // interpolating would invent half-matches and colours between
          // two classes that correspond to no slope at all.
          'raster-resampling': 'nearest',
          // A filter change repaints in place; a cross-fade would show the
          // old filter and the new one at once.
          'raster-fade-duration': 0,
        },
      },
      beforeId,
    );

    keepBulletinTerrainAboveFilter();
    raiseMarkerLayers();
    attributionSourceIds = null;
    updateMapAttribution();

    terrainAvailability = currentTerrainAvailability();
    announceTerrainFilter();
  };

  /**
   * Repaint every visible tile for the current filter, debounced.
   *
   * MapLibre 4.7.1's raster source has `setTiles`; the remove-and-re-add
   * branch is for a build that does not.
   *
   * @returns {void}
   */
  const scheduleTerrainRepaint = () => {
    clearTimeout(terrainRepaintTimer);
    terrainRepaintTimer = setTimeout(() => {
      terrainRepaintTimer = null;
      const source = map.getSource(TERRAIN_SOURCE_ID);
      if (!source) return;
      const tiles = [terrainFilterTileUrl()];
      if (typeof source.setTiles === 'function') {
        source.setTiles(tiles);
        return;
      }
      if (map.getLayer(TERRAIN_LAYER_ID)) map.removeLayer(TERRAIN_LAYER_ID);
      map.removeSource(TERRAIN_SOURCE_ID);
      installTerrainFilterLayer();
    }, TERRAIN_REPAINT_DELAY_MS);
  };

  /**
   * Switch the filter on or off, and remember it.
   *
   * @param {boolean} on
   * @returns {void}
   */
  const setTerrainFilterEnabled = (on) => {
    overlayState.terrain_filter = on;
    writeStorage(OVERLAY_STORAGE_KEY.terrain_filter, String(on));
    installTerrainFilterLayer();
    syncTerrainFilterRaster();
    refreshBulletinTerrainDay();
    // SNOW-1377: the bulletin's slopes give way to the filter while it is
    // on, and come back when it goes off — the raster, the regions'
    // `terrain` state (so the edge band shows) and the switches' state.
    // The stored problem-terrain choice is not written.
    if (BULLETIN_TERRAIN_ELIGIBLE) {
      syncBulletinTerrain();
      announceProblemTerrain();
    }
    document.dispatchEvent(new CustomEvent('snowdesk:overlay-visibility-changed'));
    announceTerrainFilter();
  };

  /**
   * Show or hide the filter's raster, as its switch says.
   *
   * @returns {void}
   */
  const syncTerrainFilterRaster = () => {
    const visibility = terrainFilterRasterShown() ? 'visible' : 'none';
    for (const layerId of OVERLAY_LAYERS.terrain_filter) {
      if (map.getLayer(layerId)) map.setLayoutProperty(layerId, 'visibility', visibility);
    }
  };

  if (TERRAIN_FILTER_ELIGIBLE && TERRAIN_CORE) {
    // The sheet's availability line moves with the camera. Announced only
    // when the answer changes, so a pan inside one state costs nothing.
    map.on('moveend', () => {
      const next = currentTerrainAvailability();
      // SNOW-1749: and so does whether the ground in the middle has a
      // bulletin, which only the Terrain panel says.
      const here = terrainDayWatched ? bulletinAtCentre() : null;
      if (next === terrainAvailability && here === terrainSyncHere) return;
      terrainAvailability = next;
      terrainSyncHere = here;
      announceTerrainFilter();
    });

    /**
     * Repaint and say so after sync's state moved: its switch, the bar
     * coming or going, or the day it paints by.
     *
     * @returns {void}
     */
    const applyTerrainSync = () => {
      scheduleTerrainRepaint();
      refreshBulletinTerrainDay();
      announceTerrainFilter();
    };

    self.pwaPhoneTabsCore?.onGateChange?.(applyTerrainSync);

    // The terrain filter's one owner of state. terrain_filter_sheet.js is
    // its only control and knows nothing about MapLibre; this owns the
    // storage, the layer and the announcement.
    window.pwaTerrainFilter = Object.freeze({
      isEnabled: () => !!overlayState.terrain_filter,
      show: () => setTerrainFilterEnabled(true),
      hide: () => setTerrainFilterEnabled(false),
      getFilter: () => TERRAIN_CORE.normaliseFilter(terrainFilter),
      setFilter(next) {
        terrainFilter = TERRAIN_CORE.normaliseFilter(next);
        terrainClassify = TERRAIN_CORE.createClassifier(terrainFilter);
        terrainPalette = TERRAIN_CORE.paletteFor(terrainFilter);
        writeStorage(TERRAIN_FILTER_STORAGE_KEY, TERRAIN_CORE.serialiseFilter(terrainFilter));
        scheduleTerrainRepaint();
        syncTerrainFilterRaster();
        announceTerrainFilter();
      },
      availability: () => terrainAvailability || currentTerrainAvailability(),
      /** @returns {boolean} Whether the bulletin sets the filter now. */
      isSynced: terrainSynced,
      /**
       * SNOW-1749: let the bulletin set the aspects and heights, or give
       * them back to the reader. Their own filter is never written.
       *
       * @param {boolean} on
       */
      setSynced(on) {
        if (!terrainSyncOffered() || terrainSync === !!on) return;
        terrainSync = !!on;
        writeStorage(TERRAIN_SYNC_STORAGE_KEY, String(terrainSync));
        applyTerrainSync();
      },
      /**
       * What the panel's date line says: the day the map is on, how its
       * bulletins stand, and whether the middle of the map has one.
       *
       * @returns {{date: ?string, status: 'loading'|'ready'|'failed', here: ?boolean}}
       */
      syncState: () => ({
        date: currentDisplayedDate,
        status: terrainSyncStatus(),
        here: bulletinAtCentre(),
      }),
      /**
       * Hold the day while the panel is open, whatever is drawn, so its
       * date line knows whether there is a bulletin. It paints nothing.
       *
       * @param {boolean} on
       */
      watchDay(on) {
        terrainDayWatched = !!on && terrainSyncOffered();
        terrainSyncHere = terrainDayWatched ? bulletinAtCentre() : null;
        if (terrainDayWatched) refreshBulletinTerrainDay();
      },
      /**
       * SNOW-1421: hold or release the raster for the mode, without
       * writing the reader's choice. Since SNOW-1586 map_mode.js only ever
       * releases it: the map is always the terrain. isEnabled() stays that choice (the
       * sheet and the menu row read it); what is drawn is it AND-ed with
       * this.
       *
       * @param {string} reason A ``pwaLayerVisibilityCore.SUPPRESSION`` value.
       * @param {boolean} active
       */
      setSuppressed(reason, active) {
        if (reason !== BULLETINS_CORE.SUPPRESSION.MAP_MODE) return;
        if (modeSuppressed('terrain_filter') === !!active) return;
        setModeSuppressedKey('terrain_filter', !!active);
        installTerrainFilterLayer();
        syncTerrainFilterRaster();
        // The bulletin's slopes give way only to a Steep terrain that is drawn.
        if (BULLETIN_TERRAIN_ELIGIBLE) {
          syncBulletinTerrain();
          announceProblemTerrain();
        }
        document.dispatchEvent(new CustomEvent('snowdesk:overlay-visibility-changed'));
        announceTerrainFilter();
      },
    });
  }

  // SNOW-979, SNOW-1194: problem terrain — every region's steep ground
  // painted by what its own bulletin says about it.
  //
  // Its own layers-menu row, "Sync with map terrain" (SNOW-1377; it was
  // "Highlight problem terrain"), under Avalanche bulletins
  // (2026-10-23; SNOW-1194 had made it the terrain filter's third colour,
  // "By bulletin", and Hugo found it hidden there: it is the bulletin drawn
  // another way, not a filter the reader sets). It is still the filter's
  // machinery with the settings taken from the bulletins. The same
  // class tiles (and the same 64-tile LRU of decoded pixels, so a tile the
  // filter fetched costs this nothing), the same terrain_filter_core
  // .paintTile, a classifier and palette per bulletin from
  // static/js/bulletin_terrain_core.js, and a region index sending each
  // pixel to its own region's rules:
  //
  //   bulletinterrain://{z}/{x}/{y}?v=<day hash>
  //     → the regions whose boxes touch the tile, each rasterised into it
  //       (none inside: paint nothing and fetch nothing)
  //     → the class tile, from the LRU or the network
  //     → paint the four states, each pixel by its own region's bulletin.
  //
  // The rules come from /api/problem-terrain/?d=<day>, one small payload
  // for the whole map, refetched when the day changes. SNOW-979 painted the
  // selected region alone, from rules in its sheet, and clicking from
  // region to region repainted one at a time (Hugo, 22 Oct: choppy). The
  // menu row and the region sheet's switch both write one
  // state, overlayState.problem_terrain, so they cannot disagree.
  //
  // SNOW-1377: Steep terrain takes precedence, off the map_modes flag.
  // While the terrain filter is on, the reader's own colours replace the
  // bulletin's slopes: this layer is not drawn and no region's fill drops
  // out for it, but its stored state is left alone, so turning the filter
  // off brings the slopes back. Turning this layer on turns the filter off.
  // SNOW-1586: behind the flag the two draw together, this one on top
  // (keepBulletinTerrainAboveFilter), because problem terrain is the day's
  // subset of steep terrain.
  //
  // The tiles exist from z12, so below it nothing paints and the choropleth
  // shows as ever. From z12 each painted region's danger fill drops out
  // (feature-state `terrain`, read by regionFillOpacity), because the layer IS
  // its danger there.
  // docs/decisions/the-bulletin-terrain-layer-paints-what-it-cannot-decide.md
  const BULLETIN_TERRAIN_CORE = self.pwaBulletinTerrainCore;
  const BULLETIN_TERRAIN_SOURCE_ID = 'bulletin-terrain';
  const BULLETIN_TERRAIN_LAYER_ID = 'bulletin-terrain-raster';
  const BULLETIN_TERRAIN_ELIGIBLE = TERRAIN_FILTER_ELIGIBLE && !!TERRAIN_CORE && !!BULLETIN_TERRAIN_CORE;
  // A scrubber in playback commits a day per frame; fetch only the day it
  // rests on.
  const BULLETIN_TERRAIN_DAY_DELAY_MS = 300;
  // Region masks by region and tile. A tile on a boundary holds two or
  // three, so this is a few times the class-tile LRU.
  const BULLETIN_TERRAIN_MASK_TILES = 256;

  /**
   * One region the day paints.
   *
   * @typedef {object} BulletinTerrainRegion
   * @property {string} regionId e.g. "CH-4115".
   * @property {number} featureId Its id in the 'regions' source.
   * @property {Array} rings Its lng/lat rings.
   * @property {Array<number>} bbox Its lng/lat box.
   * @property {Array<object>} rules Its bulletin's rules, for the terrain
   *   filter while the bulletin sets it (SNOW-1749).
   * @property {Function} classify Its bulletin's classifier.
   * @property {?Function} rate Its bulletin's SLABS rater (slabs_core.js
   *   `raterFor`), or null where the model gives no answer that day.
   */

  /**
   * The day being painted, or null before (or without) one.
   *
   * @type {?{date: string, hash: string, regions: Array<BulletinTerrainRegion>}}
   */
  let bulletinTerrainDay = null;
  // The response that day was read from, read again as more regions load.
  let bulletinTerrainRaw = null;
  // The last day whose request failed, or null.
  let bulletinTerrainFailed = null;

  // ---- the slope the risk colours are rated by (SNOW-1728) ----
  //
  // The reader's two choices, for the map's paint, the route marks and the
  // location sheet alike. Without the 40 m tiles there is nothing to choose:
  // every slope is rated by itself, and no control renders.
  const MSA_CORE = self.pwaTerrainMsaCore;
  const RISK_SLOPE_ELIGIBLE = BULLETIN_TERRAIN_ELIGIBLE && !!TERRAIN_MSA_TILE_URL && !!MSA_CORE;
  const terrainMsaCache = RISK_SLOPE_ELIGIBLE
    ? TERRAIN_CORE.createTileCache(TERRAIN_CLASS_CACHE_TILES)
    : null;
  let riskWithin40m = readStorage(RISK_SLOPE_STORAGE_KEY) !== 'point';
  let riskGentle = readStorage(RISK_GENTLE_STORAGE_KEY) !== 'false';

  /**
   * The two choices as they are drawn.
   *
   * @returns {{within40m: boolean, gentle: boolean}}
   */
  const riskSlopeOptions = () => ({
    within40m: RISK_SLOPE_ELIGIBLE && riskWithin40m,
    gentle: riskGentle,
  });

  /**
   * A short key for what the choices paint: what joins the tiles' URL and
   * says when the route marks are stale.
   *
   * @returns {string} '' while there is no choice.
   */
  const riskSlopeKey = () => {
    if (!RISK_SLOPE_ELIGIBLE) return '';
    if (!riskWithin40m) return '~point';
    return riskGentle ? '~40m' : '~40m-steep';
  };

  /**
   * The layer's tile template for a day and the choices.
   *
   * @param {?{hash: string}} day
   * @returns {string}
   */
  const bulletinTerrainTileUrl = (day) =>
    BULLETIN_TERRAIN_CORE.protocolTileUrl((day ? day.hash : 'none') + riskSlopeKey());

  /**
   * One tile of the steepest ground within 40 m, or null where there is no
   * figure to rate by, which falls back to each pixel's own slope.
   *
   * A 204 is the tileset saying it has no Swiss value there, and is cached.
   * A failed request and a broken tile are not, so the next pass over the
   * tile tries again. An abort is re-thrown, as loadTerrainClassTile's is.
   *
   * @param {{z: number, x: number, y: number}} tile
   * @param {AbortSignal} signal
   * @returns {Promise<Uint8Array|null>} One grey a pixel (terrain_msa_core.js).
   */
  const loadTerrainMsaTile = async (tile, signal) => {
    if (!MSA_CORE.tileInBounds(tile.z, tile.x, tile.y)) return null;
    const key = `${tile.z}/${tile.x}/${tile.y}`;
    const cached = terrainMsaCache.get(key);
    if (cached !== undefined) return cached;
    try {
      const response = await fetch(
        MSA_CORE.tileUrl(TERRAIN_MSA_TILE_URL, tile.z, tile.x, tile.y),
        { signal, credentials: 'omit' },
      );
      if (response.status === 204) {
        terrainMsaCache.set(key, null);
        return null;
      }
      if (!response.ok) return null;
      const greys = MSA_CORE.greysFrom(await decodeTerrainTile(await response.blob()));
      if (greys) terrainMsaCache.set(key, greys);
      return greys;
    } catch (err) {
      if (signal.aborted) throw err;
      return null;
    }
  };

  let bulletinTerrainProtocolRegistered = false;
  let bulletinTerrainFetch = null;
  let bulletinTerrainDayTimer = null;
  // Feature ids whose danger fill is dropped right now, and whether the
  // camera was at the tiles' zoom when that was last decided.
  let bulletinTerrainHidden = new Set();

  /**
   * Rebuild the level labels' source from the painted ratings and the
   * regions whose slopes are painted (SNOW-1375).
   *
   * @returns {void}
   */
  const refreshRegionLabels = () => {
    // SNOW-1529: the painted day's sub-levels, by feature id.
    const subById = new Map();
    for (const [regionId, suffix] of Object.entries(SUBGRADE_FRAME)) {
      const feature = FEATURE_BY_REGION_ID[regionId];
      if (feature) subById.set(feature.id, suffix);
    }
    const features = Object.values(FEATURE_BY_REGION_ID);
    const subgrades = map.getSource('region-subgrades');
    if (subgrades && typeof subgrades.setData === 'function') {
      const dotted = self.pwaChoroplethCore.subgradeFeatures(
        features, REGION_RATINGS, subById, bulletinTerrainHidden,
      );
      // Every rating paint lands here, a frame at a time in playback; the
      // geometry is only re-sent when the dotted set actually changed.
      const key = dotted.features.map((f) => f.id + ':' + f.properties.pattern).join('|');
      if (key !== lastSubgradeKey) {
        lastSubgradeKey = key;
        subgrades.setData(dotted);
      }
    }
    const source = map.getSource('region-labels');
    if (!source || typeof source.setData !== 'function') return;
    const labels = self.pwaChoroplethCore.regionLabelFeatures(
      features, REGION_RATINGS, bulletinTerrainHidden, subById,
    );
    const labelKey = JSON.stringify(labels.features);
    if (labelKey === lastRegionLabelKey) return;
    lastRegionLabelKey = labelKey;
    source.setData(labels);
  };
  refreshRegionLabelsHook = refreshRegionLabels;
  let bulletinTerrainAtZoom = false;
  const bulletinTerrainMasks = BULLETIN_TERRAIN_ELIGIBLE
    ? TERRAIN_CORE.createTileCache(BULLETIN_TERRAIN_MASK_TILES)
    : null;

  /**
   * Whether the layer should be drawn: its row switched on and Conditions
   * on. Off the map_modes flag the terrain filter, while drawn, takes
   * precedence (SNOW-1377). Behind the flag (SNOW-1586) it does not: the
   * map is always the terrain, and problem terrain, the day's subset of
   * steep terrain, draws over it (keepBulletinTerrainAboveFilter).
   *
   * @returns {boolean}
   */
  const bulletinTerrainShown = () =>
    PROBLEM_TERRAIN_ENABLED && !!overlayState.problem_terrain
    && (MAP_MODES_ENABLED || !terrainFilterRasterShown())
    // SNOW-1394: and Conditions off is not holding it. The stored choice is
    // untouched either way (pwaMapModeCore.problemTerrainShown).
    && !modeSuppressed('problem_terrain');

  /**
   * The layer's ``raster-opacity``: the effective Bulletin opacity step,
   * so the slopes are as strong as the region fill beside them and the 0
   * step (or a suppression such as resort-edit mode) takes them off too.
   *
   * @returns {number}
   */
  const bulletinTerrainOpacity = () => BULLETIN_TERRAIN_CORE.rasterOpacity(
    BULLETINS_CORE.effectiveOpacity(bulletinsVisibility),
  );

  /**
   * Tell the menu row, the region sheet's switch and the legend key that
   * the layer's state or its day moved.
   *
   * @returns {void}
   */
  const announceProblemTerrain = () => {
    document.dispatchEvent(new CustomEvent('snowdesk:problem-terrain-changed', {
      detail: {
        enabled: bulletinTerrainShown(),
      },
    }));
  };

  /**
   * The day's regions that touch a tile, each with its mask, and the grid
   * saying which of them holds each pixel.
   *
   * @param {{regions: Array<BulletinTerrainRegion>}} day
   * @param {{z: number, x: number, y: number}} tile
   * @returns {{hits: Array<BulletinTerrainRegion>, masks: Array<?Uint8Array>, index: ?Uint8Array}}
   */
  const bulletinTerrainAt = (day, tile) => {
    const box = BULLETIN_TERRAIN_CORE.tileBBox(tile);
    const hits = day.regions.filter((r) => BULLETIN_TERRAIN_CORE.bboxesOverlap(r.bbox, box));
    const masks = hits.map((r) => {
      const key = `${r.regionId}/${tile.z}/${tile.x}/${tile.y}`;
      let mask = bulletinTerrainMasks.get(key);
      if (mask === undefined) {
        mask = BULLETIN_TERRAIN_CORE.regionMask(r.rings, tile, TERRAIN_CORE.TILE_SIZE);
        bulletinTerrainMasks.set(key, mask);
      }
      return mask;
    });
    return { hits, masks, index: BULLETIN_TERRAIN_CORE.regionIndex(masks) };
  };

  /**
   * MapLibre's handler for `bulletinterrain://`. Like the terrain filter's,
   * it always resolves with an image — "nothing here" is transparent.
   *
   * @param {{url: string}} params
   * @param {AbortController} abortController
   * @returns {Promise<{data: ImageBitmap}>}
   */
  const bulletinTerrainProtocol = async (params, abortController) => {
    const tile = BULLETIN_TERRAIN_CORE.parseProtocolUrl(params.url);
    if (!tile) throw new Error(`problem terrain: not a tile url: ${params.url}`);
    const size = TERRAIN_CORE.TILE_SIZE;
    const out = new Uint8ClampedArray(size * size * 4);
    const day = bulletinTerrainDay;
    if (day) {
      const { hits, masks, index } = bulletinTerrainAt(day, tile);
      if (index) {
        // SNOW-1728: the 40 m figures too, where a region here is rated by
        // the model. Both requests at once; without the second the pixels
        // are rated by their own slope.
        const { within40m, gentle } = riskSlopeOptions();
        const rated = within40m && hits.some((r, k) => masks[k] && r.rate);
        const [pixels, greys] = await Promise.all([
          loadTerrainClassTile(tile, abortController.signal),
          rated ? loadTerrainMsaTile(tile, abortController.signal) : null,
        ]);
        if (pixels) {
          TERRAIN_CORE.paintTile(
            pixels, out,
            BULLETIN_TERRAIN_CORE.indexClassifier(hits.map((r) => r.classify), index, {
              steepestAt: greys ? (pixel) => MSA_CORE.degreesOf(greys[pixel]) : null,
              gentle,
            }),
            BULLETIN_TERRAIN_CORE.PALETTE, tile,
          );
        } else if (bulletinTerrainDay === day && map.getSource('regions')) {
          // A failed tile (offline and uncached, an outage) paints nothing,
          // so give the regions in it their danger fill back rather than
          // leave them blank. The next day, toggle or z12 crossing hides
          // them again and the tiles retry.
          hits.forEach((r, k) => {
            if (!masks[k] || !bulletinTerrainHidden.has(r.featureId)) return;
            bulletinTerrainHidden.delete(r.featureId);
            map.setFeatureState({ source: 'regions', id: r.featureId }, { terrain: false });
          });
        }
      }
    }
    return { data: await createImageBitmap(new ImageData(out, size, size)) };
  };

  /**
   * Install the layer's raster source and layer, hidden unless it is shown.
   * Idempotent, for the boot and styledata paths, as the terrain filter's.
   *
   * @returns {void}
   */
  const installBulletinTerrainLayer = () => {
    if (!BULLETIN_TERRAIN_ELIGIBLE) return;
    if (map.getSource(BULLETIN_TERRAIN_SOURCE_ID)) return;
    if (typeof maplibregl === 'undefined' || typeof maplibregl.addProtocol !== 'function') return;
    if (!bulletinTerrainProtocolRegistered) {
      maplibregl.addProtocol(BULLETIN_TERRAIN_CORE.PROTOCOL, bulletinTerrainProtocol);
      bulletinTerrainProtocolRegistered = true;
    }
    map.addSource(BULLETIN_TERRAIN_SOURCE_ID, {
      type: 'raster',
      tiles: [bulletinTerrainTileUrl(bulletinTerrainDay)],
      tileSize: TERRAIN_CORE.TILE_SIZE,
      minzoom: TERRAIN_CORE.MIN_ZOOM,
      maxzoom: TERRAIN_CORE.MAX_ZOOM,
      bounds: TERRAIN_CORE.COVERAGE_BOUNDS,
      // The same dataset credit as the terrain filter, word for word, so
      // updateMapAttribution's exact-string union shows it once.
      attribution: TERRAIN_CLASS_ATTRIBUTION,
    });
    // ABOVE the choropleth, unlike the terrain filter: this layer IS the
    // danger for the regions it paints (whose own fill drops out, see
    // regionFillOpacity), and the region outlines stay on top of it.
    const beforeId = map.getLayer('regions-line') ? 'regions-line' : undefined;
    map.addLayer(
      {
        id: BULLETIN_TERRAIN_LAYER_ID,
        type: 'raster',
        source: BULLETIN_TERRAIN_SOURCE_ID,
        // The source's minzoom does not gate drawing: its tiles are 256 px,
        // so MapLibre asks for z12 tiles from about map zoom 10.5. The layer
        // starts at z11 with Steep terrain (the same tiles), and so does the
        // regions' fill drop-out (syncBulletinTerrainFill), so the danger
        // fill and the slopes never both draw.
        minzoom: TERRAIN_CORE.DRAW_MIN_ZOOM,
        layout: { visibility: bulletinTerrainShown() ? 'visible' : 'none' },
        paint: {
          // The Bulletin opacity step, as the region fill (14 Nov 2026);
          // applyBulletinsVisibility repaints it when the step moves.
          'raster-opacity': bulletinTerrainOpacity(),
          // Categorical pixels, as the terrain filter's: never interpolate.
          'raster-resampling': 'nearest',
          'raster-fade-duration': 0,
        },
      },
      beforeId,
    );
    keepBulletinTerrainAboveFilter();
    raiseMarkerLayers();
    attributionSourceIds = null;
    updateMapAttribution();
  };

  /**
   * The zoom the problem-terrain layer draws from: DRAW_MIN_ZOOM, or later
   * where the staff tuning panel has moved it.
   *
   * @returns {number}
   */
  const bulletinTerrainFrom = () => gateZoom('problem_terrain', TERRAIN_CORE.DRAW_MIN_ZOOM);

  /**
   * Drop the danger fill of every painted region while the layer shows and
   * the camera is at the layer's zoom (z11), and bring back every other. Written
   * as a difference, so a call that changes nothing writes nothing.
   *
   * @param {boolean} [reset] The regions source was rebuilt (a basemap
   *   swap), so no state survives: write every wanted one again.
   * @returns {void}
   */
  const syncBulletinTerrainFill = (reset = false) => {
    if (!map.getSource('regions')) return;
    if (reset) bulletinTerrainHidden = new Set();
    bulletinTerrainAtZoom = map.getZoom() >= bulletinTerrainFrom();
    const want = new Set();
    if (bulletinTerrainShown() && bulletinTerrainAtZoom && bulletinTerrainDay) {
      for (const r of bulletinTerrainDay.regions) want.add(r.featureId);
    }
    for (const id of bulletinTerrainHidden) {
      if (!want.has(id)) map.setFeatureState({ source: 'regions', id }, { terrain: false });
    }
    for (const id of want) {
      if (!bulletinTerrainHidden.has(id)) map.setFeatureState({ source: 'regions', id }, { terrain: true });
    }
    const changed = want.size !== bulletinTerrainHidden.size
      || [...want].some((id) => !bulletinTerrainHidden.has(id));
    bulletinTerrainHidden = want;
    // SNOW-1375: a region whose slopes are painted carries no level label.
    if (changed) refreshRegionLabels();
  };

  /**
   * Read a day's payload into the regions it paints. A region not loaded on
   * the client is not on the map, so it is skipped, as everywhere else.
   *
   * @param {*} raw The parsed /api/problem-terrain/ response.
   * @returns {{date: string, hash: string, regions: Array<BulletinTerrainRegion>}}
   */
  const readBulletinTerrainDay = (raw) => {
    const day = BULLETIN_TERRAIN_CORE.normaliseDay(raw);
    const classifiers = new Map();
    const raters = new Map();
    for (const [id, rules] of day.bulletins) {
      classifiers.set(id, BULLETIN_TERRAIN_CORE.createClassifier(rules, day.zones.get(id)));
      raters.set(id, self.pwaSlabsCore.raterFor(day.zones.get(id)));
    }
    const regions = [];
    // SNOW-1195: how many regions the day's bulletins cover at all, before
    // the ones without a loaded outline drop out below. Zero is a day with
    // no bulletin, which the terrain filter's row says in words.
    let issued = 0;
    for (const [regionId, bulletinId] of day.regions) {
      issued += 1;
      const feature = FEATURE_BY_REGION_ID[regionId];
      if (!feature || feature.id == null) continue;
      const rings = BULLETIN_TERRAIN_CORE.ringsOf(feature.geometry);
      const bbox = BULLETIN_TERRAIN_CORE.ringsBBox(rings);
      if (!bbox) continue;
      regions.push({
        regionId,
        featureId: feature.id,
        rings,
        bbox,
        rules: day.bulletins.get(bulletinId),
        classify: classifiers.get(bulletinId),
        rate: raters.get(bulletinId) || null,
      });
    }
    // The count too: more regions on the map is another picture of one day.
    const hash = `${BULLETIN_TERRAIN_CORE.dayHash(day)}~${regions.length}`;
    return { date: day.date, hash, regions, issued };
  };

  /**
   * Fetch the day the map shows, if the layer shows, a saved route wants
   * its risk marks, the bulletin sets the terrain filter or its panel is
   * open (SNOW-1749), and another day is held.
   * A failed fetch paints nothing and leaves every danger fill in place;
   * the next day or toggle tries again.
   *
   * @returns {void}
   */
  const refreshBulletinTerrainDay = () => {
    // SNOW-1723: a saved route's risk marks need the day too, whether or not
    // the slopes are drawn. One fetch serves both.
    if (!BULLETIN_TERRAIN_ELIGIBLE) return;
    const synced = terrainSynced() && terrainFilterRasterShown();
    if (!bulletinTerrainShown() && !routeRiskShown() && !synced && !terrainDayWatched) return;
    // Before the regions are on the map the day would be read as covering
    // none; syncBulletinTerrain asks again once they are.
    if (!map.getSource('regions')) return;
    const date = currentDisplayedDate;
    if (!date) {
      setBulletinTerrainDay(null);
      return;
    }
    if (bulletinTerrainDay && bulletinTerrainDay.date === date) return;
    if (bulletinTerrainFetch && bulletinTerrainFetch.date === date) return;
    if (bulletinTerrainFetch) bulletinTerrainFetch.controller.abort();
    const controller = new AbortController();
    bulletinTerrainFetch = { date, controller };
    bulletinTerrainFailed = null;
    followTerrainDay();
    fetch(`/api/problem-terrain/?d=${encodeURIComponent(date)}`, { signal: controller.signal })
      .then((response) => (response.ok ? response.json() : Promise.reject(new Error(`HTTP ${response.status}`))))
      .then((raw) => {
        if (bulletinTerrainFetch && bulletinTerrainFetch.controller !== controller) return;
        bulletinTerrainFetch = null;
        if (date !== currentDisplayedDate) return;
        bulletinTerrainRaw = raw;
        setBulletinTerrainDay(readBulletinTerrainDay(raw));
      })
      .catch((err) => {
        if (controller.signal.aborted) return;
        if (bulletinTerrainFetch && bulletinTerrainFetch.controller === controller) bulletinTerrainFetch = null;
        console.warn('[map] problem terrain: could not fetch the day', date, err);
        bulletinTerrainFailed = date;
        followTerrainDay();
      });
  };

  /**
   * Point the layer at the tiles of the day and the choices held, which
   * repaints it where they differ from the ones drawn.
   *
   * @returns {void}
   */
  const repaintBulletinTerrain = () => {
    const source = map.getSource(BULLETIN_TERRAIN_SOURCE_ID);
    if (source && typeof source.setTiles === 'function') {
      source.setTiles([bulletinTerrainTileUrl(bulletinTerrainDay)]);
    }
  };

  /**
   * The day moved under the terrain filter: repaint it where the bulletin
   * sets it, and tell the open panel (SNOW-1749).
   *
   * @returns {void}
   */
  const followTerrainDay = () => {
    if (terrainSynced()) scheduleTerrainRepaint();
    if (!terrainSynced() && !terrainDayWatched) return;
    terrainSyncHere = terrainDayWatched ? bulletinAtCentre() : null;
    announceTerrainFilter();
  };

  /**
   * Paint another day (or none): new tiles, and the fills to match.
   *
   * @param {?{date: string, hash: string, regions: Array<BulletinTerrainRegion>}} day
   * @returns {void}
   */
  const setBulletinTerrainDay = (day) => {
    bulletinTerrainDay = day;
    repaintBulletinTerrain();
    syncBulletinTerrainFill();
    syncRouteRisk();
    map.triggerRepaint();
    // SNOW-1195: the row says when the day has no bulletin to paint by, so
    // it has to hear that the day moved.
    announceProblemTerrain();
    followTerrainDay();
  };

  /**
   * Bring the layer, the fills and the day in line with the row's state.
   *
   * @returns {void}
   */
  const syncBulletinTerrain = () => {
    if (!BULLETIN_TERRAIN_ELIGIBLE) return;
    installBulletinTerrainLayer();
    const shown = bulletinTerrainShown();
    if (map.getLayer(BULLETIN_TERRAIN_LAYER_ID)) {
      map.setLayoutProperty(BULLETIN_TERRAIN_LAYER_ID, 'visibility', shown ? 'visible' : 'none');
    }
    syncBulletinTerrainFill();
    syncRouteRisk();
    refreshBulletinTerrainDay();
  };

  // ---- a saved route's risk marks (SNOW-1723) ----
  //
  // Where a saved route crosses ground the SLABS model rates elevated or
  // high on the day shown, the line and its profile are marked
  // (route_risk_core.js). The day is the one above; the marks do not follow
  // the "Sync with map terrain" row, only Conditions, which holds the day.
  const ROUTE_RISK_SOURCE_ID = 'routes-risk';
  // The class per segment of each marked route, by uuid.
  let routeRiskClasses = new Map();
  let routeRiskKey = '[]';
  // What those were rated from. An edit or a refetch replaces the cache, so
  // the same day, the same cache and the same choice of slope are the same
  // marks.
  let routeRiskFrom = { day: null, routes: null, slope: '' };

  /**
   * Whether any saved route on the map can carry marks. A pending share has
   * no uuid and carries none.
   *
   * @returns {boolean}
   */
  const routeRiskShown = () =>
    PROBLEM_TERRAIN_ENABLED && !modeSuppressed('problem_terrain')
    && ((routesGeojsonCache && routesGeojsonCache.features) || []).some(
      (f) => f && f.properties && f.properties.uuid && f.properties.slope,
    );

  /**
   * The marked stretches for a routes payload, from the classes last rated.
   *
   * @param {?object} geojson The routes FeatureCollection.
   * @returns {{type: string, features: Array<object>}}
   */
  const routeRiskFor = (geojson) => {
    const core = self.pwaRouteRiskCore;
    if (!core) return { type: 'FeatureCollection', features: [] };
    // SNOW-1731: a route hidden at rest is drawn by its trip, unmarked,
    // unless its own sheet is open (a ?route= arrival, the trip sheet's
    // route link), when it is drawn, marks and all.
    const lines = self.pwaMapLinesCore;
    const drawn = lines ? lines.restCollection(geojson, selectedRoute) : geojson;
    return core.riskCollection(drawn, (uuid) => routeRiskClasses.get(uuid) || []);
  };

  /**
   * Rate every saved route against the day held, redraw the marks, and tell
   * the open profile when any changed. With no day held there are none, so a
   * day change or a failed fetch leaves no other day's marks up.
   *
   * @returns {void}
   */
  const syncRouteRisk = () => {
    const core = self.pwaRouteRiskCore;
    if (!core) return;
    const day = routeRiskShown() ? bulletinTerrainDay : null;
    const slope = riskSlopeKey();
    if (
      routeRiskFrom.day === day && routeRiskFrom.routes === routesGeojsonCache
      && routeRiskFrom.slope === slope
    ) return;
    routeRiskFrom = { day, routes: routesGeojsonCache, slope };
    const next = new Map();
    if (day) {
      const raterAt = core.regionIndex(day.regions);
      for (const feature of routesGeojsonCache.features) {
        const uuid = feature && feature.properties && feature.properties.uuid;
        if (!uuid) continue;
        const classes = core.classesOf(feature, raterAt, riskSlopeOptions());
        if (classes.some(Boolean)) next.set(String(uuid), classes);
      }
    }
    routeRiskClasses = next;
    map.getSource(ROUTE_RISK_SOURCE_ID)?.setData(routeRiskFor(routesGeojsonCache));
    const key = JSON.stringify([...next]);
    if (key === routeRiskKey) return;
    routeRiskKey = key;
    document.dispatchEvent(new CustomEvent('snowdesk:route-risk-changed'));
  };

  /**
   * The saved routes landed or changed: rate them, and fetch the day if no
   * one has. Until the regions are on the map there is nothing to rate
   * against, and syncBulletinTerrain runs once they are.
   *
   * @returns {void}
   */
  const refreshRouteRisk = () => {
    if (!BULLETIN_TERRAIN_ELIGIBLE || !map.getSource('regions')) return;
    syncRouteRisk();
    refreshBulletinTerrainDay();
  };

  // Read by the route panel's profile (route_rail.js), which redraws on
  // snowdesk:route-risk-changed.
  window.pwaRouteRisk = Object.freeze({
    /**
     * @param {?string} uuid A saved route's.
     * @returns {Array<?string>} 'elevated', 'high' or null per segment; empty
     *   for a route with no marks.
     */
    classesFor: (uuid) => routeRiskClasses.get(String(uuid)) || [],
  });

  if (RISK_SLOPE_ELIGIBLE) {
    /**
     * Repaint and re-rate by the choices as they now are, and tell the
     * layers menu and the open location sheet.
     *
     * @returns {void}
     */
    const applyRiskSlope = () => {
      repaintBulletinTerrain();
      syncRouteRisk();
      map.triggerRepaint();
      document.dispatchEvent(new CustomEvent('snowdesk:risk-slope-changed'));
    };

    // The two choices' one owner (SNOW-1728). The layers menu writes them
    // (map_basemap_picker.js); the location sheet sends them with its
    // request (map_place_sheet.js).
    window.pwaRiskSlope = Object.freeze({
      /** @returns {boolean} Rated by the steepest ground within 40 m. */
      within40m: () => riskWithin40m,
      /** @returns {boolean} Ground that is itself under 30° is coloured. */
      gentle: () => riskGentle,
      /** @param {boolean} on False rates by the slope under the point. */
      setWithin40m(on) {
        if (riskWithin40m === !!on) return;
        riskWithin40m = !!on;
        writeStorage(RISK_SLOPE_STORAGE_KEY, on ? 'radius' : 'point');
        applyRiskSlope();
      },
      /** @param {boolean} on */
      setGentle(on) {
        if (riskGentle === !!on) return;
        riskGentle = !!on;
        writeStorage(RISK_GENTLE_STORAGE_KEY, String(!!on));
        applyRiskSlope();
      },
    });
  }

  /**
   * Switching on below the layer's zoom would draw nothing, so take the
   * camera to the region's middle at the first zoom the layer draws. Only on
   * the reader's own press in a region's sheet.
   *
   * @param {string} regionId
   * @returns {void}
   */
  const zoomToBulletinTerrain = (regionId) => {
    if (map.getZoom() >= bulletinTerrainFrom()) return;
    const feature = FEATURE_BY_REGION_ID[regionId];
    if (!feature) return;
    const bbox = BULLETIN_TERRAIN_CORE.ringsBBox(BULLETIN_TERRAIN_CORE.ringsOf(feature.geometry));
    if (!bbox) return;
    map.easeTo({ center: [(bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2], zoom: bulletinTerrainFrom() });
  };

  if (BULLETIN_TERRAIN_ELIGIBLE) {
    // The fills drop out only from the layer's zoom, so a zoom across z11 is a
    // sync. A zoom inside one side of it writes nothing.
    map.on('zoomend', () => {
      if ((map.getZoom() >= bulletinTerrainFrom()) !== bulletinTerrainAtZoom) syncBulletinTerrainFill();
    });

    // SNOW-1749: a country's regions can land after the day did. Read the
    // day again, or its regions would stand unpainted, and be hatched as
    // having no bulletin, until the next day.
    document.addEventListener('snowdesk:regions-loaded', (e) => {
      if (!bulletinTerrainDay || !bulletinTerrainRaw) return;
      const issued = bulletinTerrainRaw.regions || {};
      const held = new Set(bulletinTerrainDay.regions.map((r) => r.regionId));
      const landed = (e.detail && e.detail.regionIDs) || [];
      if (landed.some((id) => id in issued && !held.has(id))) {
        setBulletinTerrainDay(readBulletinTerrainDay(bulletinTerrainRaw));
      }
    });

    // The day comes off the event: the listener that moves
    // currentDisplayedDate is registered after this one, so here it is still
    // the old day. It is the new one by the time the timer fires.
    document.addEventListener('snowdesk:date-changed', (e) => {
      const next = (e.detail && e.detail.date) || null;
      // Drop the old day at once: until the new one arrives — or for good,
      // if its fetch fails — the map must not paint one day's choropleth
      // with another day's problem terrain.
      if (bulletinTerrainDay && bulletinTerrainDay.date !== next) {
        setBulletinTerrainDay(null);
      }
      clearTimeout(bulletinTerrainDayTimer);
      bulletinTerrainDayTimer = setTimeout(refreshBulletinTerrainDay, BULLETIN_TERRAIN_DAY_DELAY_MS);
    });

    /**
     * Switch the layer on or off, and remember it.
     *
     * @param {boolean} on
     * @returns {void}
     */
    const setProblemTerrainEnabled = (on) => {
      // No control renders on a page without the layer; refuse a stray call.
      if (!PROBLEM_TERRAIN_ENABLED) return;
      overlayState.problem_terrain = on;
      writeStorage(OVERLAY_STORAGE_KEY.problem_terrain, String(on));
      // SNOW-1377: the reader asked for the bulletin's slopes, which the
      // terrain filter would hide, so it goes off. Its settings are kept.
      // SNOW-1421: not with the map_modes flag. There the two layers are in
      // different modes, so this write would change a Terrain setting from
      // Conditions, and Steep terrain is never drawn over the sync anyway.
      if (on && overlayState.terrain_filter && !MAP_MODES_ENABLED) setTerrainFilterEnabled(false);
      syncBulletinTerrain();
      document.dispatchEvent(new CustomEvent('snowdesk:overlay-visibility-changed'));
      announceProblemTerrain();
    };

    // The layer's one owner of state. Two controls write it — the layers
    // menu's "Sync with map terrain" row (map_basemap_picker.js) and the
    // region sheet's switch (SNOW-1377 took the Steep terrain sheet's out)
    // — and each reads it back from snowdesk:problem-terrain-changed, so
    // they cannot disagree. isEnabled() is what is DRAWN: false while the
    // terrain filter is on, whatever the stored choice.
    window.pwaBulletinTerrain = Object.freeze({
      isEnabled: bulletinTerrainShown,
      show: () => setProblemTerrainEnabled(true),
      hide: () => setProblemTerrainEnabled(false),
      /**
       * Switch the layer on or off; on, from a region's sheet, also take
       * the camera to where it paints.
       *
       * @param {boolean} on
       * @param {string} [regionId] The sheet's region, to zoom to when the
       *   camera is above the tiles.
       */
      setEnabled(on, regionId) {
        setProblemTerrainEnabled(on);
        if (on && regionId) zoomToBulletinTerrain(regionId);
      },
      /**
       * SNOW-1394: hold or release the layer for Terrain mode, without
       * writing the reader's choice — the bulletins' suppression shape.
       *
       * @param {string} reason A ``pwaLayerVisibilityCore.SUPPRESSION`` value.
       * @param {boolean} active
       */
      setSuppressed(reason, active) {
        if (reason !== BULLETINS_CORE.SUPPRESSION.MAP_MODE) return;
        if (modeSuppressed('problem_terrain') === !!active) return;
        setModeSuppressedKey('problem_terrain', !!active);
        syncBulletinTerrain();
        document.dispatchEvent(new CustomEvent('snowdesk:overlay-visibility-changed'));
        announceProblemTerrain();
      },
      availability: () => terrainAvailability || currentTerrainAvailability(),
    });
  }

  // SNOW-323: Install the bulletin-groupings source and line layer.
  // Idempotent — early-returns when the source already exists (called on
  // basemap swap via the styledata handler and on first l3 toggle).
  //
  // SNOW-533: solid, not dashed. MapLibre dash units are multiples of the
  // line width, so a fixed [4, 3] pattern renders at a different physical
  // scale at every zoom and fragments on short or convoluted boundary
  // segments. Distinctness now comes from weight and colour instead: the
  // boundary tracks 'regions-line''s zoom curve (the L4 micro-region ring it
  // groups) scaled so it is always the heavier of the two, and keeps its
  // green against L4's neutral black — at z9+ the two differ by 0.4px, which
  // weight alone can't carry. Inserted above 'regions-line-selected' so it
  // sits between the choropleth and the selection ring in the layer stack.
  //
  // Visibility is seeded from the Bulletins row's EFFECTIVE state — the
  // boundary is a companion to the choropleth and has no state of its own
  // (see OVERLAY_VISIBILITY_GOVERNOR, which SNOW-656 moved from ``l4`` to
  // ``bulletins``). Unlike ``regions-fill`` this one really does use
  // ``visibility``: it is a line layer, hit-tests nothing, and so has no
  // reason to stay installed-but-invisible.
  // SNOW-323: the FC currently drawn into the bulletin-groupings source (kept
  // so the basemap-swap handler can re-install the layer without a refetch),
  // and whether that layer is currently showing data vs blanked for scrub.
  let currentGroupingsFC = null;
  let groupingsDrawn = false;
  const installBulletinGroupingsLayer = (featureCollection) => {
    if (map.getSource('bulletin-groupings')) return;
    const data = featureCollection || { type: 'FeatureCollection', features: [] };
    map.addSource('bulletin-groupings', { type: 'geojson', data });
    map.addLayer(
      {
        id: 'bulletin-groupings-line',
        type: 'line',
        source: 'bulletin-groupings',
        layout: {
          visibility: BULLETINS_CORE.isEffective(bulletinsVisibility) ? 'visible' : 'none',
          'line-join': 'round',
          'line-cap': 'round',
        },
        paint: {
          'line-color': '#1a6b3c',
          // Mirrors 'regions-line''s stops (1.2 → 0.6 → 0.6) at ~1.6x, so the
          // boundary reads as a slightly heavier version of the L4 ring at
          // every zoom rather than only at one. Third stop matches L4's in
          // pinning the width past z9 against linear extrapolation.
          'line-width': [
            'interpolate', ['linear'], ['zoom'],
            5,  2.0,
            9,  1.0,
            22, 1.0,
          ],
          // Down from 0.85: a solid line lays ~75% more ink than the [4, 3]
          // dash it replaces (4/7 duty), so the same alpha would read heavier
          // than before rather than subtler.
          'line-opacity': 0.7,
        },
      },
      // Insert above regions-line-selected so grouping boundaries sit
      // between the choropleth and the selection ring.
      'regions-line-selected',
    );
    BASE_LAYER_FILTERS['bulletin-groupings-line'] =
      map.getFilter('bulletin-groupings-line') ?? null;
    raiseMarkerLayers();
  };

  // SNOW-323: L3 boundaries are fetched one day at a time, lazily, and only
  // once the scrubber has *settled*. During playback or an active drag the
  // boundary is blanked so it neither thrashes the network (one fetch per
  // intermediate frame) nor lags a frame behind the choropleth. Rapid date
  // commits — play frames, keyboard repeat — are debounced into a single
  // fetch by GROUPINGS_SETTLE_MS of quiet.
  const GROUPINGS_SETTLE_MS = 250;
  let groupingsSettleTimer = null;

  // Hide the boundary immediately (without forgetting the last good FC, which
  // the basemap-swap handler still needs). No-op when already blank.
  const blankGroupings = () => {
    if (!groupingsDrawn) return;
    const src = map.getSource('bulletin-groupings');
    if (src) src.setData(EMPTY_FEATURE_COLLECTION);
    groupingsDrawn = false;
  };

  // Draw a FeatureCollection into the source and re-apply country filters so
  // the freshly-set data respects whichever countries are currently enabled.
  const drawGroupings = (featureCollection) => {
    const src = map.getSource('bulletin-groupings');
    if (!src) return;
    currentGroupingsFC = featureCollection || EMPTY_FEATURE_COLLECTION;
    src.setData(currentGroupingsFC);
    groupingsDrawn = true;
    applyCountryFilters();
  };

  // Blank now, then (after the scrubber settles) fetch and draw the boundary
  // for `dateKey`. A new call before the timer fires cancels the pending
  // fetch, so scrubbing/playback never draws an intermediate frame.
  const scheduleGroupingsForDate = (dateKey) => {
    if (groupingsSettleTimer) clearTimeout(groupingsSettleTimer);
    blankGroupings();
    if (!dateKey) return;
    groupingsSettleTimer = setTimeout(() => {
      groupingsSettleTimer = null;
      fetchBulletinGroupingsForDate(dateKey)
        .then((fc) => {
          // Guard against a slow fetch resolving after the user has moved
          // on: only draw if this is still the displayed date. SNOW-660: with
          // no day chosen `currentDisplayedDate` is null, which matches no
          // `dateKey` a fetch was ever scheduled for — the boundary stays
          // blank, which is the same answer the choropleth gives.
          if (currentDisplayedDate === dateKey) drawGroupings(fc);
        })
        .catch(() => { /* leave the boundary blank on failure */ });
    }, GROUPINGS_SETTLE_MS);
  };

  // Cached at IIFE scope so the style.load handler (registered inside
  // the boot handler below) can re-install layers without a refetch when
  // the user picks a new basemap.
  let geojsonCache = null;
  let majorGeojsonCache = null;
  let subGeojsonCache = null;
  let resortsGeojsonCache = null;
  // SNOW-479: the current favourites FeatureCollection, retained so an
  // offline-created pin can be appended optimistically (snowdesk:favourite-
  // pending) without a network refetch — which would fail offline. Kept in
  // sync wherever favourites data is set (installFavouritesLayer and the
  // snowdesk:favourites-changed refetch). Null until the first favourite.
  let favouritesGeojsonCache = null;
  // SNOW-419: retained so the styledata re-install handler can re-add the
  // community-reports layer after a basemap swap without a refetch.
  let communityReportsGeojsonCache = null;
  // SNOW-687: same job for the saved-routes lines — the basemap-swap
  // re-install reads this rather than re-fetching an endpoint whose answer
  // has not changed (and which is unreachable offline).
  let routesGeojsonCache = null;
  // SNOW-1743: the routes read the last `snowdesk:routes-changed` started,
  // so Save as line's View can wait for the line it just saved.
  let latestRoutesRead = null;

  // SNOW-172: Snapshot of each layer's filter expression as set during
  // installRegionsLayers / installOverlayLayers.  applyCountryFilters
  // wraps these with an 'all' expression so the country filter composes
  // with — rather than overwrites — any pre-existing layer filter.
  const BASE_LAYER_FILTERS = {};

  // SNOW-524: append ``incoming``'s features onto ``existing``, skipping any
  // whose ``properties.prefix`` is already present.
  //
  // The L1/L2 caches are merged from two directions now: the country load
  // (which fetches all three tiers for every enabled country, CH included
  // since boot stopped special-casing it) and a tier's own lazy enable, which
  // fetches ``?country=ch``. Both used to be append-only and disjoint; now
  // they overlap on CH, and a plain concat would draw every Swiss outline
  // twice. Keyed on ``prefix`` because that is what the L1/L2 API emits as
  // the stable per-feature identifier (public/api.py).
  const mergeRegionFeatures = (existing, incoming) => {
    if (!incoming || !incoming.features) return existing;
    if (!existing) return incoming;
    const seen = new Set(existing.features.map(f => f.properties && f.properties.prefix));
    const fresh = incoming.features.filter(
      f => !seen.has(f.properties && f.properties.prefix),
    );
    if (fresh.length === 0) return existing;
    return { ...existing, features: [...existing.features, ...fresh] };
  };

  // SNOW-891: the countries the EAWS boundary outlines are drawn for — the
  // ACTIVE BASEMAP's coverage, read off the checked picker row's
  // ``data-basemap-countries`` (rendered from settings.BASEMAP_COUNTRIES).
  //
  // The basemap owns this scope because the basemap is what runs out at the
  // border: swisstopo, IGN and basemap.at each render blank outside their
  // own country, so an outline past it would delineate ground no tile
  // covers. The Bulletins rows are a different question entirely — they say
  // whose FORECAST to paint, and someone reading ALBINA on the Swiss basemap
  // is a normal combination, not a contradiction.
  //
  // Read from the DOM rather than a JS constant for the same reason the
  // country rows carry ``data-country-codes``: the picker is server-rendered
  // and its ``aria-checked`` is the live answer at both moments this is
  // asked. The boot IIFE marks the active row before the Map is constructed
  // (map.js:~215), and map_basemap_picker.js updates it synchronously on
  // click, before ``setStyle`` — so the ``styledata`` re-filter below reads
  // the NEW basemap, never the one being left.
  //
  // A missing, empty or unrecognised attribute falls back to all four codes.
  // The safe direction is drawing outlines nobody asked for; the unsafe one
  // is the blank map this ticket fixed.
  //
  // ``data-boundary-countries`` comes first: the ground the style draws ON
  // SCREEN, which outgrows its national coverage when the winter map runs
  // past the border (SNOW-1460, always on since SNOW-1615). Without it the
  // French and Italian outlines were filtered out on swisstopo while their
  // danger fill still painted. ``data-basemap-countries`` stays the offline
  // downloads' scope, and the fallback here for a row without the new one.
  const boundaryCountryCodes = () => {
    const active = document.querySelector(
      '#basemap-menu .basemap-menu-item[data-basemap-key][aria-checked="true"]',
    );
    const declared = ((active && (active.dataset.boundaryCountries || active.dataset.basemapCountries)) || '').trim();
    if (!declared) return [...COUNTRY_KEYS];
    const codes = declared.split(/\s+/).filter(code => COUNTRY_KEYS.includes(code));
    return codes.length > 0 ? codes : [...COUNTRY_KEYS];
  };

  // ['match', input, [values...], true, false] evaluates to true when the
  // feature's country property is in the given list, false otherwise. An
  // empty list becomes an always-false expression so the layer empties
  // cleanly rather than showing stale data.
  //
  // That always-false form must be a real EXPRESSION. It used to be
  // ``['==', false, true]``, which MapLibre parses as the LEGACY ``==``
  // filter — whose second element has to be a property name — so it
  // rejected the whole style with "layers.regions-fill.filter[1]: string
  // expected, boolean found" and the map rendered blank. Untick every
  // country and the map never came back. ``['in', x, ['literal', []]]`` is
  // unambiguously an expression and is always false.
  //
  // 'match' is used instead of 'in' because MapLibre's 'in' expression
  // requires a literal keyword as its first argument; passing
  // ['get', 'country'] (an expression) as the keyword causes the filter to
  // evaluate incorrectly in MapLibre v4, hiding all features.
  const countryMatchFilter = (codes) => (
    codes.length > 0
      ? ['match', ['get', 'country'], codes.map(code => code.toUpperCase()), true, false]
      : ['in', ['get', 'country'], ['literal', []]]
  );

  // SNOW-891: the two halves of the split. The Bulletins provider rows filter
  // the bulletin DATA — the choropleth fill and the per-provider grouping
  // boundary (handled separately below, on its array property). The EAWS
  // boundary tiers are filtered by the basemap instead.
  //
  // Before this they were one list, so unticking every provider fed the
  // always-false expression to all seven layers and the map drew nothing at
  // all — Major / Minor / Micro still ticked, no outlines anywhere. SNOW-658
  // relabelled these rows from countries to providers without narrowing what
  // they filtered, and this is that narrowing.
  // SNOW-1375: the edge band and level label are bulletin data too.
  // SNOW-1529: and so are the sub-level dots.
  const BULLETIN_DATA_LAYER_IDS = [
    'regions-fill', 'regions-subgrade', 'regions-edge', 'regions-level-label',
  ];
  const BOUNDARY_LAYER_IDS = [
    'regions-line', 'regions-line-unsupported', 'regions-label',
    'sub-regions-line', 'sub-regions-label',
    'major-regions-line', 'major-regions-label',
  ];

  // SNOW-172: Apply the country filters to every region layer. Any layer
  // that was given a filter at install time has its base filter preserved by
  // composing ['all', baseFilter, countryFilter]; layers with no base filter
  // receive the country filter alone.
  //
  // Note: 'regions-line-selected' is intentionally excluded from both lists.
  // It has no filter — selection visibility is driven entirely via paint
  // (line-opacity with a feature-state case expression), since MapLibre v4
  // does not support feature-state expressions inside layer filters.  The
  // selection ring only appears on features the user has actually clicked
  // (which must already be present in regions-fill), so skipping the country
  // filter here is safe — a user cannot click a fill feature the country
  // FILTER has excluded, which is what matters here. SNOW-656 made the fill
  // hideable by opacity rather than visibility, and a transparent feature IS
  // still clickable — deliberately, so borders stay tappable with the colour
  // off — but that is orthogonal: filtering removes the feature outright.
  //
  // SNOW-1185: the three micro-region layers also drop every region no
  // provider has ever rated (``covered === false``) unless the Boundaries
  // section's "Show unsupported regions" row is on. Composed here rather
  // than at install time because it changes at runtime, and BASE_LAYER_FILTERS
  // is the install-time snapshot every other composer starts from. The
  // country filter stays the LAST term, which is where readers of the
  // composition (tests/js/test_map_boundaries_follow_basemap.js) look for it.
  //
  // SNOW-1196: regions-line takes the covered-only term ALWAYS, since the
  // uncovered ring is the dashed 'regions-line-unsupported', which takes
  // NOTHING_FILTER while the row is off.
  const UNSUPPORTED_REGION_LAYER_IDS = new Set([
    'regions-fill', 'regions-label', 'regions-edge', 'regions-level-label',
    'regions-subgrade',
  ]);
  const SUPPORTED_ONLY_FILTER = ['!=', ['get', 'covered'], false];
  const NOTHING_FILTER = ['==', ['literal', 1], ['literal', 0]];
  const unsupportedTerm = (layerId) => {
    if (layerId === 'regions-line') return SUPPORTED_ONLY_FILTER;
    if (layerId === 'regions-line-unsupported') return overlayState.unsupported ? null : NOTHING_FILTER;
    return UNSUPPORTED_REGION_LAYER_IDS.has(layerId) && !overlayState.unsupported
      ? SUPPORTED_ONLY_FILTER
      : null;
  };
  const applyCountryFilters = () => {
    const enabled = COUNTRY_KEYS.filter(code => countryState[code]);
    const providerFilter = countryMatchFilter(enabled);
    const boundaryFilter = countryMatchFilter(boundaryCountryCodes());
    const setComposed = (layerId, countryFilter) => {
      if (!map.getLayer(layerId)) return;
      const terms = [
        BASE_LAYER_FILTERS[layerId],
        unsupportedTerm(layerId),
      ].filter(Boolean);
      const composed = terms.length ? ['all', ...terms, countryFilter] : countryFilter;
      map.setFilter(layerId, composed);
    };
    // SNOW-1394: in Terrain the fill is only the region tap's target and the
    // level label carries the bare name — neither shows the day — so both
    // follow the boundaries' basemap filter, not the providers'. A region
    // whose boundary is drawn is then named and tappable whichever bulletin
    // providers are switched on (docs/decisions/boundaries-follow-the-basemap.md).
    const terrain = modeSuppressed('bulletins');
    for (const layerId of BULLETIN_DATA_LAYER_IDS) {
      // The edge band and the dots show the day, so they keep the providers'.
      const followsBoundaries = terrain
        && layerId !== 'regions-edge' && layerId !== 'regions-subgrade';
      setComposed(layerId, followsBoundaries ? boundaryFilter : providerFilter);
    }
    for (const layerId of BOUNDARY_LAYER_IDS) setComposed(layerId, boundaryFilter);
    // regions-line-selected is intentionally absent from both lists above.
    // It has no filter — selection visibility is paint-driven via line-opacity
    // and feature-state, which cannot appear in filter expressions (MapLibre v4).
    // Country filtering is implicit: only features visible through regions-fill
    // (which does carry the provider filter) can be clicked and selected.
    //
    // SNOW-1185: it does take the covered-only term, though. A region can be
    // selected without a click — from search, a ``#REGION-ID`` hash, or
    // before "Show unsupported regions" is switched back off — and an
    // unfiltered ring would then outline a region the map is hiding.
    // ``covered`` is a static property, so this is an ordinary filter.
    if (map.getLayer('regions-line-selected')) {
      map.setFilter(
        'regions-line-selected',
        overlayState.unsupported ? null : SUPPORTED_ONLY_FILTER,
      );
    }

    // SNOW-323: bulletin-groupings-line carries a ``countries`` JSON *array*
    // rather than a scalar ``country`` string, so the scalar 'match' filter
    // above cannot be reused.  Build a membership filter using MapLibre's
    // 'in' expression (value, array form — first arg is the needle, second
    // is ['get', 'countries'] which resolves to the feature's array).
    // Compose with its base filter if one was snapshotted at install time.
    //
    // SNOW-891: this is bulletin DATA — the boundary between one provider's
    // bulletins and the next — so it takes the PROVIDER filter, not the
    // basemap's. It is the second half of BULLETIN_DATA_LAYER_IDS, separate
    // only because its property is an array.
    if (map.getLayer('bulletin-groupings-line')) {
      const arrayFilter = enabled.length > 0
        ? ['any', ...enabled.map(c => ['in', c.toUpperCase(), ['get', 'countries']])]
        : ['in', ['get', 'country'], ['literal', []]];
      const base = BASE_LAYER_FILTERS['bulletin-groupings-line'];
      const composed = base ? ['all', base, arrayFilter] : arrayFilter;
      map.setFilter('bulletin-groupings-line', composed);
    }
  };

  // SNOW-172: Lazy-fetch a country's L1 + L2 + L4 GeoJSON and merge it
  // into the existing MapLibre sources. loadedCountries prevents re-fetching.
  //
  // SNOW-524: make sure a country's season-ratings feed is present in Cache
  // Storage, fetching it only if it isn't. Used for the boot country, whose
  // ratings were fetched too early in the page's life to be seen by the
  // service worker on a first-ever visit; on every later visit the entry is
  // already there and this makes no request at all.
  //
  // Resolves true when the feed is cached (or was just fetched successfully) —
  // i.e. when the country's dot may honestly go green. Never throws.
  const ensureRatingsCached = async (code) => {
    const url = RATINGS_URL + '?country=' + code;
    try {
      if ('caches' in window) {
        const hit = await caches.match(new Request(new URL(url, location.origin)));
        if (hit) return true;
      }
    } catch (_e) {
      // Cache Storage unavailable — fall through to the network.
    }
    return fetch(url).then(r => r.ok).catch(() => false);
  };

  // SNOW-1529: the same for a country's sub-level feed — the fifth of
  // map_layer_sync_status.js's COUNTRY_FEED_PATHS. Only Switzerland's ever
  // holds anything (getSeasonSubdivisions reads it), but every country's is
  // cached, so the offline dot asks one question of every country. With no
  // feed configured there is nothing to cache, which counts as cached.
  //
  // Resolves true when the feed is cached or was just fetched. Never throws.
  const ensureSubdivisionsCached = async (code) => {
    if (!RATING_SUBDIVISIONS_URL) return true;
    const url = RATING_SUBDIVISIONS_URL + '?country=' + code;
    try {
      if ('caches' in window) {
        const hit = await caches.match(new Request(new URL(url, location.origin)));
        if (hit) return true;
      }
    } catch (_e) {
      // Cache Storage unavailable — fall through to the network.
    }
    return fetch(url).then(r => r.ok).catch(() => false);
  };

  // SNOW-1745: one network fetch per country at a time. A country link
  // switches the provider row on, whose toggle asks for the ratings once
  // the geometry is in, while the link waits for them itself before it
  // frames the country; without this the two asks fetched the season
  // twice. Only the fetch is shared: every caller still paints the
  // payload, so a caller that runs after the geometry lands colours the
  // regions an earlier one could not see.
  const ratingsInFlight = new Map();
  const fetchRatingsPayload = (code) => {
    let pending = ratingsInFlight.get(code);
    if (!pending) {
      pending = fetch(RATINGS_URL + '?country=' + code)
        .then(r => { if (!r.ok) throw new Error('ratings fetch failed'); return r.json(); })
        .catch(() => null)
        .finally(() => ratingsInFlight.delete(code));
      ratingsInFlight.set(code, pending);
    }
    return pending;
  };

  // SNOW-891: fetch one country's season ratings, merge them into the shared
  // season cache, and paint the day on screen with them. Lifted out of
  // ``ensureCountryLoaded`` unchanged, because a country can now be LOADED
  // before its provider row is switched on — boot loads every country the
  // basemap outlines — and the toggle that reveals it then needs this leg on
  // its own, without the geometry fetch that carried it before.
  //
  // Resolves true when the feed answered, i.e. when the country's dot may
  // honestly go green. Never throws.
  const loadCountryRatings = async (code) => {
    // Guarded here as well as at the ``ensureCountryLoaded`` call site: the
    // country-toggle path calls this directly, and a page with no
    // ``data-ratings-url`` would otherwise fetch the string "null".
    if (!RATINGS_URL) return false;
    // SNOW-891: the feed is fetched once per country per session and kept.
    // A provider row can be switched off and on repeatedly, and every
    // switch-on needs this function for its PAINT — the regions the filter
    // has only now revealed would otherwise sit grey until the next date
    // change. Re-fetching a season payload (~40 KB) to redraw a frame the
    // session already holds is the cost this memo removes; it is not
    // ``loadedCountries``' job, which answers about geometry and is set
    // before any provider row claims the country.
    const countryRatings = COUNTRY_RATINGS.get(code) || await fetchRatingsPayload(code);
    const ok = !!countryRatings;
    if (countryRatings) {
      COUNTRY_RATINGS.set(code, countryRatings);
      // Merge into SEASON_RATINGS_PROMISE payload if it has resolved.
      //
      // SNOW-891: guarded on ``mergedRatings`` because this function now runs
      // more than once per country. The cache may not exist on the first run
      // — boot loads every country the basemap outlines, before anything has
      // asked for a season — so the merge is retried on a later call rather
      // than skipped for the session; merging the same payload twice is
      // harmless but pointless.
      if (SEASON_RATINGS_PROMISE && !mergedRatings.has(code)) {
        mergedRatings.add(code);
        SEASON_RATINGS_PROMISE.then((cache) => {
          for (const [dateKey, regions] of Object.entries(countryRatings)) {
            if (!cache[dateKey]) cache[dateKey] = {};
            Object.assign(cache[dateKey], regions);
          }
          // SNOW-236: Notify the scrubber that the merged cache now includes
          // this country's ratings so it can re-derive effectiveTodayKey.
          document.dispatchEvent(new CustomEvent('snowdesk:country-ratings-loaded', {
            detail: { code },
          }));
        }).catch(() => {});
      }
      // Paint the currently-displayed date for the new country's regions.
      // We use the display date from countryRatings directly rather than
      // relying on the season cache promise completing first.
      // Which date is currently being displayed — the committed date
      // first, ``?d=`` behind it, exactly as a basemap swap resolves it.
      //
      // SNOW-660: this used to read ``readUrlDateParam()`` alone, on the
      // reasoning that ``commitDate`` now writes ``?d=`` for every
      // chosen day. It does — but it is not the only thing that commits
      // one. The timelapse paints a frame per tick and only syncs the
      // URL where playback settles, so a country toggled on mid-playback
      // would find a bare URL, skip its paint, and leave the new
      // country's regions grey beside correctly-graded neighbours. The
      // precedence helper is the codebase's existing answer to exactly
      // this question, and using it keeps the two callers from drifting.
      //
      // ``currentDisplayedDate`` is declared at this IIFE's top level,
      // below this function but above every call site (a country toggle
      // click and the map's boot handler), so it is initialised by the
      // time this runs.
      //
      // Null still means nothing has been chosen: the paint is skipped
      // rather than invented — and only the paint, so the caller's sync-dot
      // bookkeeping still runs.
      const paintDate = self.pwaChoroplethCore.repaintDateForStyleSwap(
        currentDisplayedDate, readDisplayDate(),
      );
      if (MAP && paintDate) {
        const frame = countryRatings[paintDate] || {};
        // Mirror the paintTodayRatings guard: setFeatureState is a no-op
        // if the source has not finished loading. Gate on isSourceLoaded
        // and defer via a one-shot sourcedata listener if not yet ready.
        // SNOW-623: `clearMissing: false` — this frame names only the
        // newly-loaded country's regions, so clearing the ones it
        // omits would wipe every country already on the map.
        const paintNewCountry = () => {
          self.pwaChoroplethCore.paintRatingsFrame(choroplethDeps(), frame, {
            clearMissing: false,
          });
        };
        if (MAP.isSourceLoaded('regions')) {
          paintNewCountry();
        } else {
          const onSourceReady = (e) => {
            if (e.sourceId === 'regions' && MAP.isSourceLoaded('regions')) {
              MAP.off('sourcedata', onSourceReady);
              paintNewCountry();
            }
          };
          MAP.on('sourcedata', onSourceReady);
        }
      }
    }
    // SNOW-1529: the country's sub-level feed rides with its ratings, on
    // every path that reaches here (a country load and a provider toggle),
    // so the offline dot — which needs both — can go green. After the
    // paint, so the colours never wait on it.
    return ok && ensureSubdivisionsCached(code);
  };

  // SNOW-524: ``isBootCountry`` marks the one country the boot block has
  // already partly loaded on the critical path (CH). It is NOT a
  // default-country exemption — boot runs this function for CH exactly as for
  // any country the user toggles on, so CH ends up with the same four feeds
  // cached. The flag only avoids redoing work boot already did:
  //
  //   - L4 geometry is already fetched AND installed, so re-fetching it here
  //     would merge CH's polygons into ``geojsonCache`` a second time and
  //     duplicate every feature.
  //   - Season ratings are already fetched into ``SEASON_RATINGS_PROMISE``,
  //     which IS the cache this function otherwise merges into — so there is
  //     nothing to merge and no second fetch to make.
  // SNOW-1186: every country load writes its merged geometry through this,
  // so boot can hold the writes while its countries land and flush each
  // source once. Unheld it applies at once. Pure half in
  // country_load_core.js.
  // The longest boot holds geometry back for a slow sibling. Long enough
  // to cover the three foreign countries landing on a phone connection,
  // short enough that a hung one never leaves the rest undrawn for long.
  const BOOT_GEOMETRY_HOLD_MS = 5000;
  const sourceBatch = self.pwaCountryLoadCore.createSourceBatch((id, data) => {
    const source = map.getSource(id);
    if (source) source.setData(data);
    // SNOW-1375: a country's regions just joined the map — their level
    // labels with them, even on a day with no rating to paint for them.
    if (id === 'regions') refreshRegionLabels();
  });

  const _loadCountry = async (
    code,
    {
      isBootCountry = false,
      userInitiated = false,
      onGeometryMerged = null,
      boundaryOnly = false,
    } = {},
  ) => {
    if (loadedCountries.has(code)) return;
    const upper = code.toUpperCase();
    // SNOW-898: which of this country's four feeds this load must actually
    // fetch. Pure, and unit-tested in country_load_core.js — the rule it
    // carries is SNOW-524's, and it is one character away from the bug that
    // ticket fixed (see that module's header).
    const plan = self.pwaCountryLoadCore.planCountryFeeds({
      isBootCountry,
      hasRegionsUrl: !!REGIONS_URL,
      hasMajorUrl: !!MAJOR_REGIONS_URL,
      hasSubUrl: !!SUB_REGIONS_URL,
      hasRatingsUrl: !!RATINGS_URL,
      boundaryOnly,
    });
    try {
      const [newRegions, newMajor, newSub] = await Promise.all([
        plan.regions ? fetch(REGIONS_URL + '?country=' + code).then(r => {
          if (!r.ok) throw new Error('regions fetch failed');
          return r.json();
        }) : Promise.resolve(null),
        // The two optional legs swallow their own failure so a partial load
        // degrades rather than rejecting — which is exactly why the sync-dot
        // decision below cannot read a successful CALL as complete data.
        plan.major ? fetch(MAJOR_REGIONS_URL + '?country=' + code).then(r => {
          if (!r.ok) throw new Error('major fetch failed');
          return r.json();
        }).catch(() => null) : Promise.resolve(null),
        plan.sub ? fetch(SUB_REGIONS_URL + '?country=' + code).then(r => {
          if (!r.ok) throw new Error('sub fetch failed');
          return r.json();
        }).catch(() => null) : Promise.resolve(null),
      ]);

      // SNOW-812: which of the three per-country feeds actually answered.
      // Each of the two optional ones swallows its own failure with
      // `.catch(() => null)`, so a partially-loaded country renders as a
      // map with missing boundaries and no error anywhere.
      window.pwaDebugLog?.record('net', 'country.load', {
        country: code,
        regions: newRegions ? (newRegions.features || []).length : null,
        major: newMajor ? (newMajor.features || []).length : null,
        sub: newSub ? (newSub.features || []).length : null,
      });

      // Merge new features into the existing caches and update the sources.
      if (newRegions && newRegions.features && geojsonCache) {
        // Assign numeric ids to new features, continuing from the current max.
        const startId = Object.keys(FEATURE_BY_ID).length;
        newRegions.features.forEach((f, i) => {
          f.id = startId + i;
          const regionID = f.properties.id;
          f.properties.regionID = regionID;
          // SNOW-239: No property-based rating. Choropleth colour is
          // set exclusively via setFeatureState after ratings arrive.
          REGION_LOOKUP[f.id] = f.properties;
          FEATURE_BY_ID[f.id] = f;
          FEATURE_BY_REGION_ID[regionID] = f;
        });
        geojsonCache = {
          ...geojsonCache,
          features: [...geojsonCache.features, ...newRegions.features],
        };
        sourceBatch.push('regions', () => geojsonCache);
        // Notify the search section so it can extend the index with the
        // newly-loaded regions (snowdesk:regions-loaded listener in the
        // search block is idempotent via INDEXED_REGIONS).
        document.dispatchEvent(new CustomEvent('snowdesk:regions-loaded', {
          detail: { regionIDs: newRegions.features.map(f => f.properties.regionID) },
        }));
      }

      // SNOW-493 finding 5: retain L1/L2 results unconditionally, mirroring
      // the merge-always behaviour geojsonCache (L4) uses above. Previously
      // this was gated on ``majorGeojsonCache``/``subGeojsonCache`` already
      // being non-null — which is only true once the user has enabled L1/L2
      // at least once — so fetching a country before that first enable
      // silently discarded its L1/L2 data. loadedCountries then marks the
      // country as loaded, so a later L1/L2 enable never re-fetches it and
      // the foreign hierarchy stays permanently missing. Create the cache
      // here if it doesn't exist yet so the data survives for that later
      // enable to pick up (see the matching merge in ensureOverlayLoaded).
      if (newMajor && newMajor.features) {
        majorGeojsonCache = mergeRegionFeatures(
          majorGeojsonCache,
          { type: 'FeatureCollection', features: [...newMajor.features] },
        );
        sourceBatch.push('major-regions', () => majorGeojsonCache);
      }

      if (newSub && newSub.features) {
        subGeojsonCache = mergeRegionFeatures(
          subGeojsonCache,
          { type: 'FeatureCollection', features: [...newSub.features] },
        );
        sourceBatch.push('sub-regions', () => subGeojsonCache);
      }

      // SNOW-1186: this country's geometry is in the caches. Boot is waiting
      // on this, not on the whole load — the ratings below can take seconds
      // longer, and nothing about drawing the outlines needs them.
      if (onGeometryMerged) onGeometryMerged();

      // SNOW-518: the L1/L2/L4 feeds just fetched for this country have now
      // flowed through the SW cache — green their dashboard dots so the layers
      // menu reflects the newly-available offline data. Guarded on the same
      // feature-presence checks as the merges above; markCached no-ops for keys
      // not actually loaded.
      //
      // SNOW-524: these tier marks stay optimistic, but the dashboard's probe
      // is no longer country-agnostic — ``_probeEveryCountry`` now requires the
      // tier to be cached for EVERY enabled country before it paints green. So
      // a mark here can briefly over-claim (this country is cached, another
      // enabled one isn't); the next popover-open ``refresh()`` re-probes and
      // corrects it. The country's own dot is marked at the end of this
      // function, once its ratings feed has been fetched too.
      if (newRegions && newRegions.features) window.pwaLayerSyncStatus?.markCached('l4');
      if (newMajor && newMajor.features) window.pwaLayerSyncStatus?.markCached('l1');
      if (newSub && newSub.features) window.pwaLayerSyncStatus?.markCached('l2');

      loadedCountries.add(code);

      // SNOW-239: Fetch the new country's ratings and merge them into the
      // season cache so scrubber/timelapse frames immediately include it.
      // Also paint the current visible date so new regions colour straight
      // away without waiting for the next scrubber interaction.
      // SNOW-524: did every feed this country's dot depends on actually land?
      // L1/L2 swallow their own errors (``.catch(() => null)``) so a partial
      // load doesn't reject — which means the country dot must not be greened
      // off a successful *call*, only off complete data.
      let ratingsOk = false;
      if (plan.ratings === 'ensure-cached') {
        // Boot already fetched this country's season ratings into
        // SEASON_RATINGS_PROMISE, so there is nothing to fetch or merge — but
        // that fetch can still be missing from Cache Storage: on a first-ever
        // visit it runs before the service worker controls the page, so it is
        // never intercepted and never cached. Top it up only when it really is
        // absent, which costs one request on a first visit and none after.
        ratingsOk = await ensureRatingsCached(code);
        // SNOW-1529: the sub-levels ride with the ratings; the dot needs both.
        ratingsOk = (await ensureSubdivisionsCached(code)) && ratingsOk;
      } else if (plan.ratings === 'fetch') {
        // SNOW-891 extracted this body into `loadCountryRatings`; SNOW-898
        // replaced the `RATINGS_URL &&` guard with the plan, which is the
        // same condition named rather than re-derived at the call site.
        ratingsOk = await loadCountryRatings(code);
      }
      // SNOW-898: green the country's own dot, or hand off to a real probe.
      // The two rules that decide it — SNOW-524's "a feed boot already
      // fetched counts as landed, but a successful CALL is not complete
      // data", and SNOW-658's "an optimistic mark is a lie for a grouped
      // provider row" — live in country_load_core.js, where they are named
      // and tested rather than being a conditional under a comment.
      //
      // Marking is optimistic on purpose: the SW's ``cache.put`` isn't
      // awaited inside ``_staleWhileRevalidate``, so an immediate re-probe
      // would race the write. The next popover-open ``refresh()`` re-verifies
      // against real cache state and self-corrects. A ``refresh`` here is
      // also what stops a partial load leaving the row pulsing forever after
      // its optimistic markSyncing.
      const rowKey = overlayKeyForCountry(code);
      const dotAction = self.pwaCountryLoadCore.syncDotAction({
        isBootCountry,
        regionsLoaded: !!newRegions,
        majorLoaded: !!newMajor,
        subLoaded: !!newSub,
        ratingsOk,
        rowCountryCount: countryCodesFor(rowKey).length,
      });
      if (dotAction === 'mark-cached') {
        window.pwaLayerSyncStatus?.markCached(rowKey);
      } else {
        window.pwaLayerSyncStatus?.refresh();
      }
    } catch (err) {
      console.warn('[map] Failed to load country', upper, err);
      // SNOW-524: revert the toggle rather than leaving it switched on over an
      // empty map with no feedback — but ONLY for a user-initiated toggle.
      //
      // The boot restore path calls this too, and reverting there PERSISTS
      // ``false`` for a country the user never touched: one offline boot, or
      // any transient fetch failure, would permanently switch Switzerland off.
      // Turn every country off and the map has nothing to draw, so a single
      // failed boot load left the map blank on every subsequent visit. A boot
      // failure means "not cached yet", not "the user doesn't want this
      // country" — leave the preference alone and just re-probe the dots.
      if (!userInitiated) {
        window.pwaLayerSyncStatus?.refresh();
        return;
      }
      // SNOW-658: the revert is GROUP-ATOMIC — every code the failing code's
      // row switches, not just the one that threw.
      //
      // A row is one bulletin provider, and ALBINA's covers two countries, so
      // one tap fires two of these loads. Reverting only the failing code left
      // the row unchecked while the country that HAD loaded stayed on the map,
      // and persisted, so it survived a reload: boot's ``every()`` seed
      // computes the row as off while still seeding countryState.at = true and
      // drawing Austria. The user could not clear it either — re-toggling
      // short-circuits on ``loadedCountries.has('at')``, so the drift only
      // resolved if a later retry of ``it`` happened to succeed. Reverting the
      // whole group means the row reads off and shows nothing, which is the
      // only pair of states a reader can act on.
      //
      // ``loadedCountries`` is deliberately untouched: the country that loaded
      // really is cached, and only the ENABLED state is being reverted.
      const rowKey = overlayKeyForCountry(code);
      const groupCodes = countryCodesFor(rowKey);
      for (const member of groupCodes) {
        countryState[member] = false;
        COUNTRY_STATE[member] = false;
        writeStorage(COUNTRY_STORAGE_KEY(member), 'false');
      }
      const row = document.querySelector(
        `#basemap-menu [data-overlay-key="${rowKey}"]`,
      );
      // Derived, not hardcoded to 'false': the row is checked only when every
      // code it switches is on, which is the same rule the boot seed applies.
      // Identical to 'false' today — the loop above just cleared them all —
      // but it cannot drift if the group grows a third member or the revert
      // semantics change.
      if (row) {
        row.setAttribute(
          'aria-checked',
          groupCodes.every((member) => countryState[member]) ? 'true' : 'false',
        );
      }
      // Now removes every member of the group from the map, including one that
      // loaded successfully moments ago.
      applyCountryFilters();
      // SNOW-524: the country is no longer enabled, so re-probe to re-judge the
      // country-scoped tier dots without it — otherwise they'd stay stuck grey
      // on account of a country that's just been switched back off.
      window.pwaLayerSyncStatus?.refresh();
      revealOfflineToast('map-offline-toast-layer');
    }
  };

  // SNOW-891: the in-flight loads, keyed by country code — the same shape
  // ``overlayLoading`` gives the lazy overlay tiers, and for the same reason
  // (SNOW-493 P1).
  //
  // ``loadedCountries`` only flips true once a load SETTLES, so it cannot
  // answer "is this already happening". Two calls that overlap therefore both
  // pass its guard and both merge their L4 answer into ``geojsonCache`` — a
  // plain concat, not the prefix-deduped ``mergeRegionFeatures`` the L1/L2
  // caches use — so every polygon in that country is drawn twice, with its
  // ratings and L1/L2 feeds fetched twice for good measure.
  //
  // The overlap was rare while only the boot loop and a provider toggle
  // called this. Binding the boundaries to the basemap gave it a third
  // caller that fires on every swap, over a set of countries the swap itself
  // chooses: opening on OpenFreeMap (all four loading) and switching basemap
  // twice before they settle is now an ordinary thing to do.
  const countryLoading = {};

  /**
   * Load one country's geometry and ratings, at most once at a time.
   *
   * @param {string} code A ``COUNTRY_KEYS`` member.
   * @param {{isBootCountry?: boolean, userInitiated?: boolean}} [opts]
   * @returns {Promise<void>}
   */
  const ensureCountryLoaded = (code, opts = {}) => {
    if (loadedCountries.has(code)) return Promise.resolve();
    const start = () => {
      const work = _loadCountry(code, opts).finally(() => {
        delete countryLoading[code];
      });
      countryLoading[code] = work;
      return work;
    };
    const pending = countryLoading[code];
    if (!pending) return start();
    // A user-initiated call must not lose its revert-on-failure by joining a
    // load it did not ask for: the boot and basemap paths pass no
    // ``userInitiated``, so a failure there leaves the provider row switched
    // on and empty. Wait for the load in flight, and take over only if it did
    // not leave the country loaded — which is the failure case, and the only
    // one where the revert has anything to do.
    if (!opts.userInitiated) return pending;
    return pending.then(() => (loadedCountries.has(code) ? undefined : start()));
  };

  // SNOW-492: reveal the per-overlay "unavailable offline" toast by id —
  // remove `hidden`, add `flex` (per _toast.html's display note; the base
  // class list deliberately omits `flex` so both idioms that toggle it,
  // this one and sw_register.js's, can coexist). overlays.js's shared
  // data-toast-timeout auto-dismiss and "×" handler take it from there.
  // Best-effort: a missing element (template not rendered, e.g. an older
  // cached shell) is a silent no-op rather than a thrown error.
  const revealOfflineToast = (id) => {
    try {
      const el = document.getElementById(id);
      if (!el) return;
      el.classList.remove('hidden');
      el.classList.add('flex');
    } catch (_e) {
      // Non-fatal — the toast is a nice-to-have, not load-bearing.
    }
  };

  // SNOW-235: Lazy-load an overlay tier (l1 / l2 / …) on first use.
  // Modelled on ensureCountryLoaded — guard flag prevents duplicate fetches,
  // errors degrade silently (no layer install), applyCountryFilters is called
  // after install so freshly-added L1/L2 layers respect the active country
  // filter immediately.
  const overlayLoaded = {
    l1: false, l2: false, l3: false, favourites: false,
    community_reports: false,
    // SNOW-1742: the trip lines installed for Your season.
    your_season: false,
  };

  // SNOW-493 P1: the in-flight load promise per key. ``overlayLoaded`` only
  // flips true after the fetch settles, so a rapid on → off → on (the user
  // re-enables a tier before its first request returns) would otherwise
  // pass the guard twice and start a second fetch. For l1/l2 both responses
  // concatenate into majorGeojsonCache/subGeojsonCache, duplicating every
  // country feature — invisible until the next basemap swap reinstalls the
  // source from that cache. Reusing the pending promise collapses the
  // second enable onto the first fetch, so the merge happens exactly once.
  const overlayLoading = {};

  // The ``?route_share=`` deep link's one-shot ``sourcedata`` listener, held
  // out here so the failure branch of the routes load below can reach it.
  //
  // It is bound inside ``openRouteShareDeepLink`` and unbinds itself on the
  // first routes load it sees — but a routes load that FAILS never installs
  // the layer, so no ``sourcedata`` ever fires and the listener stays bound
  // for the rest of the session, running on every subsequent source event
  // the map makes. Null whenever nothing is waiting.
  let routeShareSourceDataListener = null;

  /**
   * Unbind the route-share deep link's pending ``sourcedata`` listener.
   *
   * Idempotent, and safe to call when nothing is waiting — which is the
   * common case, since a deep link is a small minority of arrivals.
   *
   * @returns {void}
   */
  const dropRouteShareSourceDataListener = () => {
    if (!routeShareSourceDataListener) return;
    map.off('sourcedata', routeShareSourceDataListener);
    routeShareSourceDataListener = null;
  };

  // SNOW-891: fetch one boundary tier's GeoJSON for every country the ACTIVE
  // BASEMAP draws. Both tier endpoints REQUIRE a single ``?country=`` and 400
  // without one (apps/public/api.py) — there is no all-countries form — so the
  // client asks per code and merges the answers.
  //
  // This replaced a hardcoded ``?country=ch``, which was correct only while
  // the tiers were Swiss by default: enabling Major on the Austrian basemap
  // fetched Switzerland and drew nothing where the user was looking.
  //
  // Resolves to the collections that answered, which may be fewer than were
  // asked for — one country's feed uncached and the device offline, say. A
  // partial answer is still worth drawing: outlines for the countries that
  // did load beat no outlines at all, which is the failure this ticket is
  // about. Only an empty result is treated as a failure by the callers.
  const fetchBoundaryTier = async (url) => {
    const results = await Promise.all(
      boundaryCountryCodes().map(code => fetch(url + '?country=' + code)
        .then(r => (r.ok ? r.json() : null))
        .catch(() => null)),
    );
    return results.filter(Boolean);
  };

  const _loadOverlay = async (key) => {
    if (key === 'l1') {
      if (!MAJOR_REGIONS_URL) return;
      const collections = await fetchBoundaryTier(MAJOR_REGIONS_URL);
      if (collections.length === 0) {
        revealOfflineToast('map-offline-toast-layer');
        return;
      }
      // SNOW-493 finding 5: merge into any L1 data already retained by
      // ensureCountryLoaded (e.g. a foreign country toggled on before L1's
      // first enable) rather than overwriting it — otherwise this first
      // fetch would wipe out data for a country that's already loaded and
      // will never be re-fetched.
      for (const data of collections) {
        majorGeojsonCache = mergeRegionFeatures(majorGeojsonCache, data);
      }
      installOverlayLayers(majorGeojsonCache, subGeojsonCache);
    } else if (key === 'l2') {
      if (!SUB_REGIONS_URL) return;
      const collections = await fetchBoundaryTier(SUB_REGIONS_URL);
      if (collections.length === 0) {
        revealOfflineToast('map-offline-toast-layer');
        return;
      }
      // SNOW-493 finding 5: same merge as L1 above, for L2's retained data.
      for (const data of collections) {
        subGeojsonCache = mergeRegionFeatures(subGeojsonCache, data);
      }
      installOverlayLayers(majorGeojsonCache, subGeojsonCache);
    } else if (key === 'l3') {
      // Fetch the currently-displayed day's boundary and draw it immediately
      // (no settle delay; that only applies while the scrubber is moving).
      if (!BULLETIN_GROUPINGS_URL) return;
      // SNOW-660: the boundary is per-day, so with no day asked for there is
      // nothing to fetch. Install the source EMPTY rather than not at all,
      // and fall THROUGH to the `overlayLoaded[key] = true` below rather
      // than returning: `drawGroupings` silently no-ops without a source,
      // and the date-changed handler that would fill it in is gated on the
      // tier being loaded — so either shortcut would leave the boundary
      // blank for the rest of the session, including after a day is chosen.
      const dateKey = currentDisplayedDate;
      if (!dateKey) {
        installBulletinGroupingsLayer(null);
      } else {
        const fc = await fetchBulletinGroupingsForDate(dateKey).catch(() => null);
        if (!fc) {
          // Deliberately silent, unlike every other tier here. Those load in
          // response to the user clicking their toggle, so a failure owes
          // them an explanation. This one loads automatically alongside L4 —
          // and its endpoint is network-only (per-date data, excluded from
          // sw.js's STATIC_PATHS), so it fails on every offline boot.
          // Toasting that would fire an "unavailable offline" message at a
          // user who asked for nothing and whose choropleth is working fine.
          // Returns (unlike the no-date case above) so the tier stays
          // unloaded and a later enable can retry the fetch.
          return;
        }
        installBulletinGroupingsLayer(fc);
        currentGroupingsFC = fc;
        groupingsDrawn = true;
      }
    } else if (key === 'favourites') {
      // SNOW-414: eligible-gated — anonymous/ineligible visitors never see
      // the toggle, but guard the fetch too in case this is ever reached
      // some other way (e.g. the eager boot-time call below).
      if (!FAVOURITES_ELIGIBLE || !FAVOURITES_URL) return;
      const data = await fetch(FAVOURITES_URL)
        .then(r => r.json()).catch(() => null);
      if (data) {
        // SNOW-492: write-through — favourites never expire, so the
        // cached copy is installed as-is on a later offline read-back.
        window.pwaMapOverlayCache?.putOverlay('favourites', data);
        installFavouritesLayer(data);
      } else {
        const cached = await window.pwaMapOverlayCache?.getOverlay('favourites');
        if (!cached) {
          revealOfflineToast('map-offline-toast-favourites');
          return;
        }
        installFavouritesLayer(cached);
      }
    } else if (key === 'community_reports') {
      // SNOW-419: flag-gated only (no auth eligibility) — guard the fetch
      // in case this is ever reached some other way (e.g. the eager
      // boot-time restore below).
      if (!COMMUNITY_REPORTS_ELIGIBLE || !COMMUNITY_REPORTS_URL) return;
      if (!(await fetchCommunityReports())) {
        // SNOW-492: offline, read back the last live-and-recent payload and
        // re-stamp it against today — reports that have aged out of the
        // window since it was cached drop out here, as they would online.
        const cached = await window.pwaMapOverlayCache?.getOverlay('community_reports');
        // SNOW-493 finding 8: no cached copy at all is genuinely
        // unavailable offline. So is a malformed one (``.features`` not an
        // array). A valid but EMPTY collection is a successful answer and
        // installs as zero pins.
        if (!cached || !Array.isArray(cached.features)) {
          revealOfflineToast('map-offline-toast-community_reports');
          return;
        }
        communityReportsPayload = cached;
        communityReportsToday = cached;
        communityReportsGeojsonCache = stampCommunityReports(cached);
        installCommunityReportsLayer(communityReportsGeojsonCache);
      }
    } else if (key === 'weather') {
      // SNOW-761: no eligibility gate at all, like community_reports — the
      // feed is public. Guard on the URL alone in case this is ever reached
      // some other way (e.g. the boot-time restore below).
      if (!WEATHER_URL) return;
      const data = await fetch(WEATHER_URL).then(r => r.json()).catch(() => null);
      if (data) {
        // SNOW-492: write-through. The payload carries the whole forecast
        // window, so a cached copy stays useful for every date in it rather
        // than for the day it was fetched on.
        window.pwaMapOverlayCache?.putOverlay('weather', data);
        installWeatherLayer(data);
      } else {
        const cached = await window.pwaMapOverlayCache?.getOverlay('weather');
        if (!cached) {
          revealOfflineToast('map-offline-toast-weather');
          return;
        }
        installWeatherLayer(cached);
      }
    } else if (key === 'routes') {
      // SNOW-687: eligible-gated like favourites (flag + authenticated) —
      // the switch only exists in the DOM for an eligible user, but guard
      // the fetch too in case this is ever reached some other way.
      if (!ROUTES_ELIGIBLE || !ROUTES_URL) return;
      // SNOW-1731: the trips' lines, read beside the routes and drawn into
      // the layers installRoutesLayer adds. Not awaited: it lands on its
      // own, unless the routes cannot be read (below).
      // SNOW-1742: one read, shared with Your season's load.
      const tripLinesRead = ensureTripLinesRead();
      const data = await fetch(ROUTES_URL).then(r => r.json()).catch(() => null);
      if (data) {
        // Write-through, like favourites: a route never expires (it is the
        // user's own stored geometry), so the cached copy is installed
        // as-is on a later offline read-back.
        window.pwaMapOverlayCache?.putOverlay('routes', data);
        installRoutesLayer(data);
      } else {
        const cached = await window.pwaMapOverlayCache?.getOverlay('routes');
        // SNOW-1731: the trips' lines are drawn into the layers
        // installRoutesLayer adds, so with no routes they would never draw.
        const tripLinesHeld = (await tripLinesRead)
          && ((tripLinesCache && tripLinesCache.features) || []).length > 0;
        if (!cached && (queuedRouteFeatures.length || tripLinesHeld)) {
          // SNOW-1262: nothing cached, but a route drawn offline is waiting
          // to sync, or a trip's line was read or held — draw that much
          // rather than nothing. The toast still says the saved routes
          // could not be read.
          revealOfflineToast('map-offline-toast-routes');
          installRoutesLayer({ type: 'FeatureCollection', features: [] });
        } else if (!cached) {
          revealOfflineToast('map-offline-toast-routes');
          // Nothing will be installed, so the deep link's one-shot listener
          // is waiting for an event that can no longer happen. Release it
          // here rather than leaving it to run on every source event for the
          // rest of the session.
          dropRouteShareSourceDataListener();
          return;
        } else {
          installRoutesLayer(cached);
        }
      }
    } else if (key === 'your_season') {
      // SNOW-1742: the reader's recordings, from the trip lines the routes
      // read too. Installed whether or not Routes is on; with nothing read
      // or held there is nothing to draw, and the key stays unloaded so a
      // later tick tries again.
      if (!TRIP_LINES_URL) return;
      if (!(await ensureTripLinesRead())) return;
      installTripLines();
      raiseMarkerLayers();
    }
    overlayLoaded[key] = true;
    // Apply country filters to the freshly-added layers so they
    // respect whichever countries are currently enabled.
    applyCountryFilters();
    // SNOW-910: a write may be waiting on this overlay. Its payload is
    // NOT the answer — this load may have started before the write, or
    // been served from the offline cache — so hand the question to
    // `confirmRouteWrite`, which issues a read of its own. Inert unless a
    // write is actually outstanding.
    if (key === 'routes') confirmRouteWrite();

  };

  // SNOW-235 / SNOW-493 P1: public entry point. Short-circuits if the tier
  // is already loaded, reuses any in-flight load for the same key (see
  // ``overlayLoading`` above), and otherwise starts one — clearing the slot
  // on settle so a genuine later retry (e.g. after an offline failure that
  // left ``overlayLoaded[key]`` false) can attempt the fetch again.
  // SNOW-1504: the resorts feed, read once. Not an overlay: nothing
  // switches it. It loads when a resort is asked for (openResort) and when
  // the reader is known to have a saved one (syncFavouritedResortIds), and
  // installs the resorts source, which draws only those.
  let resortsFeedLoading = null;
  /**
   * Fetch ``/api/resorts.geojson`` once into ``resortsGeojsonCache`` and
   * install the resorts layers from it.
   *
   * Resolves once the feed is on the map, or with nothing drawn when it
   * could not be read — the slot is then cleared so the next ask tries
   * again. A caller that needs the resort reads ``resortsGeojsonCache``
   * afterwards.
   *
   * @returns {Promise<void>}
   */
  const ensureResortsFeed = () => {
    if (resortsGeojsonCache) {
      // Mid basemap swap the style refuses a new source; the styledata
      // handler re-installs from this cache once the new style is up.
      if (map.isStyleLoaded()) installResortsLayer(resortsGeojsonCache);
      return Promise.resolve();
    }
    if (!RESORTS_GEOJSON_URL) return Promise.resolve();
    if (!resortsFeedLoading) {
      resortsFeedLoading = fetch(RESORTS_GEOJSON_URL)
        .then((r) => (r.ok ? r.json() : null))
        .catch(() => null)
        .then((data) => {
          if (!data || !Array.isArray(data.features)) return;
          resortsGeojsonCache = data;
          installResortsLayer(resortsGeojsonCache);
        })
        .catch(() => {})
        .finally(() => {
          resortsFeedLoading = null;
        });
    }
    return resortsFeedLoading;
  };

  const ensureOverlayLoaded = (key) => {
    if (overlayLoaded[key]) return Promise.resolve();
    if (overlayLoading[key]) return overlayLoading[key];
    const work = _loadOverlay(key).finally(() => {
      delete overlayLoading[key];
    });
    overlayLoading[key] = work;
    return work;
  };

  // The explainer shares the normal loaders, feature state and paint rules.
  // No independent GeoJSON renderer or copied danger-colour expressions.
  if (layerExplainerRequested) {
    window.snowdeskLayerExplainer = {
      async prepare(key) {
        await window.snowdeskMapState.ready;
        if (key) await ensureOverlayLoaded(key);
        return {
          date: currentDisplayedDate,
          favouritesEligible: FAVOURITES_ELIGIBLE,
          // The explainer's capture is always flat.
          fillOpacity: regionFillOpacity(
            BULLETINS_CORE.regionsFillLayout(true, bulletinsVisibility).opacity || 0.5,
            false,
          ),
        };
      },
      // SNOW-172: the explainer captures a fixed Swiss view, but the country
      // filters belong to the user. Someone following only France or ALBINA
      // has ``ch`` off, and ``applyCountryFilters`` then keeps every Swiss
      // region and bulletin feature out of the style — so the capture would
      // photograph blank sheets. Turn CH on for the duration and hand back a
      // restore function.
      //
      // SNOW-891 narrowed what this covers: the L1, L2 and L4 OUTLINES no
      // longer read ``countryState`` at all — they follow the basemap. They
      // are Swiss here for a different reason, and by construction rather
      // than by this call: ``?layers=exploded`` forces the initial basemap to
      // ``swisstopo_winter`` (see ``initialBasemapKey``), whose declared
      // coverage is CH alone. So the geometry this turns back on is the fill
      // and the grouping boundary, and the outlines are Swiss whatever the
      // visitor's own basemap preference is. Deliberately mutates the in-memory state
      // only: ``COUNTRY_STORAGE_KEY`` is never written, so the preference
      // survives the demo untouched, and ``ensureCountryLoaded`` is called
      // without ``userInitiated`` so a failed fetch degrades silently rather
      // than reverting the row.
      async focusSwitzerland() {
        if (countryState.ch) return () => {};
        countryState.ch = true;
        COUNTRY_STATE.ch = true;
        try {
          await ensureCountryLoaded('ch');
        } catch (_e) {
          // Offline or a failed feed — the filter still comes off, and the
          // build's own missing-layer check reports what could not be drawn.
        }
        applyCountryFilters();
        return () => {
          countryState.ch = false;
          COUNTRY_STATE.ch = false;
          applyCountryFilters();
        };
      },
    };
  }
  // SNOW-897: the layer ids for each overlay now live in ONE table,
  // ``OVERLAY_LAYERS`` in map_state.js, which map_basemap_picker.js reads
  // too. There used to be a near-identical copy here and another there —
  // five entries duplicated verbatim, four only here, one only there — and
  // telling a partition from a copy meant reading sixty lines of comment
  // across two files. Neither consumer enumerates the table; both look keys
  // up, so one table serves both and each resolves the keys it drives.

  /**
   * Whether a panel-driven overlay is actually drawn on the map right now.
   *
   * SNOW-658: the FIRST id in each group of ``OVERLAY_LAYERS`` is that
   * overlay's principal
   * layer — the one carrying its markers ('favourites-pin',
   * 'community-reports-clusters'). Every id in a group is installed by one
   * function and flipped by one loop, so the principal layer answers for the
   * group; reading it off the table rather than naming a second literal
   * keeps the group definition the only place layer ids are written down.
   *
   * @param {string} key - ``'favourites'`` or ``'community_reports'``.
   * @returns {boolean} True when that overlay's layers are on the map.
   */
  const panelOverlayPainted = (key) => layerPainted(OVERLAY_LAYERS[key][0]);

  // SNOW-235: Bridge for the basemapPickerInit IIFE — dispatched when
  // the user enables an overlay tier that hasn't been fetched yet.
  // We fetch the GeoJSON, install the layers, then make them visible.
  document.addEventListener('snowdesk:overlay-load', (e) => {
    const { key } = e.detail;
    // Captured before the await: ensureOverlayLoaded short-circuits for an
    // already-loaded key, so this distinguishes a first load (which fetches
    // the current day itself) from a re-enable (which does not, and may be
    // holding a boundary for whatever day was showing when it was hidden).
    const wasLoaded = overlayLoaded[key];
    ensureOverlayLoaded(key).then(() => {
      // SNOW-493 finding 4: the fetch above is async, so the user may have
      // toggled the overlay off again before it settled. Unconditionally
      // setting 'visible' here would revive an overlay the user just
      // disabled. Re-read the persisted state from localStorage — the
      // module's live source of truth for overlay visibility (the
      // picker writes it on every click; ``overlayState`` itself is only
      // re-seeded from it at boot and after a basemap swap, per the
      // SNOW-473 comment above the ``styledata`` handler) — rather than
      // trusting the boot-time ``overlayState`` value.
      // Read the governing key, not necessarily this one: the bulletin
      // boundary (l3) has no persisted state and follows L4 (see
      // OVERLAY_VISIBILITY_GOVERNOR). Every other key governs itself.
      const gov = governorFor(key);
      // SNOW-656: ``bulletins`` stores a STEP (0 / 0.25 / … / 1), not a
      // boolean, so it cannot go through readBoolStorage — that returns
      // ``v === 'true'``, which is false for every step including "1", and
      // the re-seed below would then zero the very preference that triggered
      // this load. (Choosing a step dispatches the l3 lazy-load, so the bug
      // fired on every step the user picked, a tick later, with nothing on
      // screen to explain it.) Its own read is in seedFromLegacy's shape.
      let stillEnabled;
      if (gov === 'bulletins') {
        const step = BULLETINS_CORE.seedFromLegacy(
          readStorage(OVERLAY_STORAGE_KEY.bulletins),
          readStorage(OVERLAY_STORAGE_KEY.l4),
          overlayState.bulletins,
        );
        overlayState.bulletins = step;
        // A re-read of persisted state, not a click, so it takes
        // ``setPreference`` (mechanical) rather than ``choose`` — which would
        // clear the downloads suppression on the user's behalf and revive the
        // choropleth under the download squares.
        bulletinsVisibility = BULLETINS_CORE.setPreference(bulletinsVisibility, step);
        // What gets painted is the step AND-ed with any active suppression: a
        // boundary made visible here while the downloads overlay is on would
        // be exactly the fight this ticket removed.
        stillEnabled = BULLETINS_CORE.isEffective(bulletinsVisibility);
      } else {
        stillEnabled = readBoolStorage(OVERLAY_STORAGE_KEY[gov], overlayState[gov]);
        overlayState[gov] = stillEnabled;
      }
      // SNOW-1394: Terrain mode holds the dated overlays whatever their
      // preference; the preference itself was re-read above, not written.
      if (modeSuppressed(key) || modeSuppressed(gov)) stillEnabled = false;
      const visibility = stillEnabled ? 'visible' : 'none';
      for (const layerId of OVERLAY_LAYERS[key]) {
        if (map.getLayer(layerId)) {
          map.setLayoutProperty(layerId, 'visibility', visibility);
        }
      }
      // The boundary is per-date, and scrubbing while L4 is off deliberately
      // skips refetching it (see the date-changed handler). So a re-enable can
      // reveal a boundary belonging to an earlier day, sitting over a
      // choropleth that has moved on. Refetch for the day now showing.
      // SNOW-660: with no day asked for this passes null, and
      // scheduleGroupingsForDate's own falsy guard blanks the boundary and
      // schedules nothing — a re-enable reveals no day's outline until one
      // is chosen.
      if (key === 'l3' && stillEnabled && wasLoaded) {
        scheduleGroupingsForDate(currentDisplayedDate);
      }
      // SNOW-1742: the recordings follow the day and the tick.
      if (key === 'your_season') syncRecordedDay();
      // SNOW-761: the weather symbols have exactly the l3 problem above, for
      // exactly the l3 reason. ``refreshWeatherSourceData`` does nothing
      // while the overlay is off, so a day scrubbed to — or a pan made —
      // while it was hidden never reached the source, and a re-enable would
      // reveal an earlier day's icons over the current choropleth. Only for
      // a re-enable: a FIRST load installs the layer with the current day
      // already projected, and the guard inside would refuse this call
      // anyway until the fetch had installed the source.
      if (key === 'weather' && stillEnabled && wasLoaded) {
        refreshWeatherSourceData();
      }
      // SNOW-1196: a re-enable installs nothing, so the weather-window-loaded
      // announcement does not fire; map_weather_window.js hears this instead.
      if (key === 'weather') announceOverlayVisibility();
      // SNOW-505: a successful lazy-load means the tier's GeoJSON has now
      // flowed through the SW (STATIC_PATHS → stale-while-revalidate cache)
      // or been written to the overlay IDB store, so it is now available
      // offline. Optimistically flip its sync dot green in real time —
      // tying the toggle action to its offline availability — rather than
      // waiting for the next popover open to re-probe. ``overlayLoaded[key]``
      // is true only after a successful fetch (the offline-toast paths in
      // ``_loadOverlay`` early-return, leaving it false), so this never
      // over-claims on a failed load; markCached itself no-ops for l3
      // (network-only, genuinely never cached) so that dot stays grey.
      if (overlayLoaded[key]) window.pwaLayerSyncStatus?.markCached(key);
      // SNOW-658 review: this is where a lazy overlay's paint actually
      // changes — the caller that dispatched this event announced a tick
      // ago, before the fetch above had installed anything, so without this
      // the roundel's overlay state would stay off for an overlay now on the
      // map (or, on a re-enable of an already-loaded layer, off for a layer this
      // handler's own loop has just made visible). A settled fetch that
      // installed nothing announces too: it says "still not drawn", which
      // is the state this whole distinction exists to keep honest.
      announceOverlayVisibility();
    }).catch(() => {
      announceOverlayVisibility();
    });
  });

  // ==== SNOW-1394, SNOW-1421: each mode's suppression of the other's ====
  //
  // SUPPRESSION, NEVER PREFERENCE. A mode takes the other mode's own layers
  // off the map without touching a single stored choice — no show(), no
  // hide(), no writeStorage — so coming back brings each one back exactly
  // as the reader had it. The pieces:
  //
  //   - ``modeSuppressedKeys`` (seeded at boot, before any install, from
  //     ?mode= or the stored mode) says which keys are held;
  //   - every install asks ``overlayDrawn`` for its initial visibility, and
  //     the overlay-load handler AND-s its re-read preference with it, so a
  //     lazy load or a basemap swap never paints a held layer;
  //   - ``holdOverlayLayers`` runs on every
  //     ``snowdesk:overlay-visibility-changed`` as a backstop, for a
  //     control that paints a held overlay ("Find a route" switches the SAC
  //     tours on from Conditions, recording the reader's choice; the mode
  //     then holds them like any other);
  //   - ``releaseOverlay`` brings a key back on its own load path, which
  //     re-reads the preference and catches the layer up with the day;
  //   - window.pwaMapModeState lets the two modules that draw their own
  //     layers (ski_tours.js, rest_zones.js) read and set the held keys, so
  //     their first install is already held (SNOW-1421).

  /** The lazily installed keys a release reloads through overlay-load. */
  const MODE_LAZY_KEYS = Object.freeze(['weather']);

  /**
   * The held keys the backstop leaves alone: rest_zones.js owns those
   * layers and shows them while a route is drawn, in either mode (Hugo,
   * 3 Nov 2026), which a blanket hide would undo.
   */
  const MODE_SELF_HELD_KEYS = Object.freeze(['rest_zones']);

  /**
   * Add or remove one key from Terrain's held set.
   *
   * @param {string} key
   * @param {boolean} active
   * @returns {void}
   */
  const setModeSuppressedKey = (key, active) => {
    if (active) modeSuppressedKeys.add(key);
    else modeSuppressedKeys.delete(key);
  };

  /**
   * Hide every layer of a held overlay. Never shows anything.
   *
   * @param {string} key An ``OVERLAY_LAYERS`` key.
   * @returns {void}
   */
  const holdOverlayLayers = (key) => {
    for (const layerId of OVERLAY_LAYERS[key] || []) {
      if (map.getLayer(layerId)) map.setLayoutProperty(layerId, 'visibility', 'none');
    }
  };

  /**
   * Bring a released overlay back as the reader left it. The preference is
   * re-read from storage — the module's live source of truth for the
   * picker's keys — and an overlay the reader had off stays off.
   *
   * @param {string} key
   * @returns {void}
   */
  const releaseOverlay = (key) => {
    if (modeSuppressed(key)) return;
    const on = readBoolStorage(OVERLAY_STORAGE_KEY[key], overlayState[key]);
    overlayState[key] = on;
    if (!on) return;
    if (MODE_LAZY_KEYS.includes(key)) {
      document.dispatchEvent(new CustomEvent('snowdesk:overlay-load', { detail: { key } }));
      return;
    }
    for (const layerId of OVERLAY_LAYERS[key] || []) {
      if (map.getLayer(layerId)) map.setLayoutProperty(layerId, 'visibility', 'visible');
    }
  };

  /**
   * The weather and field-observation hooks: hold or release one overlay
   * for the mode. Only ``SUPPRESSION.MAP_MODE`` is a reason it takes.
   *
   * @param {string} key ``weather`` or ``community_reports`` (SNOW-1586).
   * @param {string} reason A ``pwaLayerVisibilityCore.SUPPRESSION`` value.
   * @param {boolean} active Whether the reason is now in force.
   * @returns {void}
   */
  const setOverlaySuppressed = (key, reason, active) => {
    if (reason !== BULLETINS_CORE.SUPPRESSION.MAP_MODE) return;
    if (modeSuppressed(key) === !!active) return;
    setModeSuppressedKey(key, !!active);
    if (active) holdOverlayLayers(key);
    else releaseOverlay(key);
    announceOverlayVisibility();
  };

  document.addEventListener('snowdesk:overlay-visibility-changed', () => {
    for (const key of modeSuppressedKeys) {
      if (!MODE_SELF_HELD_KEYS.includes(key)) holdOverlayLayers(key);
    }
  });

  // SNOW-1421: the held set, for the modules outside this IIFE that draw
  // their own layers. ski_tours.js and rest_zones.js load after map.js and
  // read ``isSuppressed`` for each install, so a Conditions boot never
  // paints a stored-on SAC layer; their setSuppressed hooks write through
  // ``hold``. Only the MAP_MODE reason reaches here, so ``hold`` takes the
  // key alone. Inert off the flag: nothing is ever held.
  window.pwaMapModeState = Object.freeze({
    /**
     * @param {string} key An ``overlayState`` key.
     * @returns {boolean} Whether the mode holds it off the map.
     */
    isSuppressed: (key) => modeSuppressed(key),
    /**
     * @param {string} key An ``overlayState`` key.
     * @param {boolean} active Whether the mode now holds it.
     * @returns {void}
     */
    hold: (key, active) => setModeSuppressedKey(key, !!active),
  });

  // ==== SNOW-656: the Bulletins row ====
  //
  // Everything that can change what the choropleth and the bulletin boundary
  // are doing funnels through ``applyBulletinsVisibility``: the step control,
  // resort-edit mode, and every re-install after a basemap swap. Three
  // independent writers of one layer's visibility is how this drifts —
  // before SNOW-656 there were already two (the picker's toggle loop and
  // map_edit_resorts.js's direct hide).

  /**
   * Paint the two Bulletins layers from ``bulletinsVisibility``, and mirror
   * the result onto the layers-menu row.
   *
   * ``regions-fill`` is hidden by OPACITY rather than visibility — it is the
   * map's hit-test target, and a layer at ``visibility: none`` returns
   * nothing from ``queryRenderedFeatures``, so hiding it that way would
   * leave visible borders that cannot be tapped. See
   * ``regionsFillLayout``'s own docstring for the four-quadrant table.
   *
   * The row shows the EFFECTIVE value, not the stored preference, so a user
   * whose choropleth has been taken off the map by a mode they are in
   * (resort-edit) can see why rather than finding it mysteriously missing.
   *
   * @returns {void}
   */
  const applyBulletinsVisibility = () => {
    const effective = BULLETINS_CORE.isEffective(bulletinsVisibility);
    const fill = BULLETINS_CORE.regionsFillLayout(overlayDrawn('l4'), bulletinsVisibility);
    if (map.getLayer('regions-fill')) {
      map.setLayoutProperty('regions-fill', 'visibility', fill.visibility);
      map.setPaintProperty('regions-fill', 'fill-opacity', regionFillOpacity(fill.opacity));
    }
    // SNOW-1529: the sub-level dots take the fill's visibility and its
    // opacity expression at SUBLEVEL_DOTS.fraction of the step — 2-D and
    // 3-D alike.
    if (map.getLayer('regions-subgrade')) {
      map.setLayoutProperty('regions-subgrade', 'visibility', fill.visibility);
      map.setPaintProperty('regions-subgrade', 'fill-opacity', subgradeOpacity(fill.opacity));
    }
    // SNOW-1375: the band and label follow the same step, and the off step
    // hides both (the fill stays installed at 0 so borders remain tappable;
    // these have nothing to tap).
    const closeZoomShown = fill.opacity > 0 ? 'visible' : 'none';
    // Terrain mode (SNOW-1394) holds the level, but the regions are still
    // drawn, so from z10 the same label layer carries the bare name. It
    // follows the Micro regions row, as regions-label does below z10.
    const namesOnly = modeSuppressed('bulletins') && overlayDrawn('l4');
    if (map.getLayer('regions-edge')) {
      const edgePaint = regionEdgePaint(fill.opacity);
      map.setLayoutProperty('regions-edge', 'visibility', closeZoomShown);
      map.setPaintProperty('regions-edge', 'line-opacity', edgePaint.opacity);
      // SNOW-1452: z9 in 3-D, z10 flat; its maxzoom is MapLibre's default.
      // Written only on a change of view, not on every repaint.
      if (edgePaint.minzoom !== edgeMinZoom) {
        map.setLayerZoomRange('regions-edge', edgePaint.minzoom, 24);
        edgeMinZoom = edgePaint.minzoom;
      }
    }
    if (map.getLayer('regions-level-label')) {
      map.setLayoutProperty(
        'regions-level-label', 'visibility', namesOnly ? 'visible' : closeZoomShown,
      );
      map.setLayoutProperty(
        'regions-level-label', 'text-field', ['get', namesOnly ? 'name' : 'text'],
      );
    }
    if (map.getLayer('bulletin-groupings-line')) {
      map.setLayoutProperty(
        'bulletin-groupings-line', 'visibility', effective ? 'visible' : 'none',
      );
    }
    // Problem terrain is the bulletin drawn on the slopes, so it follows the
    // same step (Hugo, 14 Nov 2026).
    if (BULLETIN_TERRAIN_ELIGIBLE && map.getLayer(BULLETIN_TERRAIN_LAYER_ID)) {
      map.setPaintProperty(BULLETIN_TERRAIN_LAYER_ID, 'raster-opacity', bulletinTerrainOpacity());
    }
    // Mirror the EFFECTIVE step onto the control's five segments by direct
    // DOM write — the control
    // is wired in a sibling IIFE and IS its own state. Effective, not
    // preferred: while something is suppressing the choropleth the control
    // must read 0, so the user can see why the colour went.
    //
    // Document-wide rather than scoped to one container: the control has
    // moved twice (a roundel flyout under SNOW-656, the layers menu's
    // "Bulletin opacity" row since the two-capsule column), and the
    // attribute is the contract, not where it sits.
    const shown = fill.opacity;
    for (const seg of document.querySelectorAll('[data-bulletins-step]')) {
      const step = Number(seg.dataset.bulletinsStep);
      seg.setAttribute('aria-checked', step === shown ? 'true' : 'false');
    }
  };

  /**
   * Add or remove a suppression on the Bulletins layers and repaint.
   *
   * Exposed to the sibling IIFEs that need it — ``map_edit_resorts.js``
   * suppresses for the length of resort-edit mode — so they never reach for
   * ``setLayoutProperty('regions-fill', …)`` themselves. The downloads
   * overlay used to be the other caller; it no longer suppresses anything.
   *
   * @param {string} reason A ``pwaLayerVisibilityCore.SUPPRESSION`` value.
   * @param {boolean} active Whether the reason is now in force.
   * @returns {void}
   */
  const setBulletinsSuppressed = (reason, active) => {
    const wasEffective = BULLETINS_CORE.isEffective(bulletinsVisibility);
    bulletinsVisibility = active
      ? BULLETINS_CORE.suppress(bulletinsVisibility, reason)
      : BULLETINS_CORE.unsuppress(bulletinsVisibility, reason);
    // SNOW-1394: Terrain mode holds the bulletins and their grouping
    // outline. The region boundaries stay: a region is fixed and exists
    // beyond the day's bulletin (Hugo, 4 Nov 2026), so the tiers the reader
    // chose stay drawn, and the fill stays installed at opacity 0 as the
    // region tap's target. Resort-edit mode suppresses the colour alone.
    if (reason === BULLETINS_CORE.SUPPRESSION.MAP_MODE) {
      for (const key of ['bulletins', 'l3']) {
        setModeSuppressedKey(key, active);
      }
      // The fill and the names change which filter they follow.
      applyCountryFilters();
    }
    applyBulletinsVisibility();
    // The boundary is per-date and lazily fetched, so coming back may need
    // the day now showing — the step control's own reasoning.
    if (!wasEffective && BULLETINS_CORE.isEffective(bulletinsVisibility)) {
      document.dispatchEvent(new CustomEvent('snowdesk:overlay-load', {
        detail: { key: 'l3' },
      }));
    }
    announceOverlayVisibility();
  };

  // The named channel for modules outside this IIFE — currently
  // map_edit_resorts.js, which suppresses for the length of resort-edit mode.
  // A window bridge rather than a bare identifier for the reason map_state.js
  // spells out: a top-level ``const`` in a classic script is NOT a window
  // property, so a consumer reaching for ``window.setBulletinsSuppressed``
  // would silently get ``undefined`` (finding M1). Frozen, and a function
  // rather than a property, because the state changes after this is built.
  window.pwaBulletinsLayer = Object.freeze({
    setSuppressed: setBulletinsSuppressed,
    isVisible: () => BULLETINS_CORE.isEffective(bulletinsVisibility),
  });

  // SNOW-1394: the weather symbols' suppression hook, the bulletins' shape.
  // The stored preference is never written: what is drawn is that
  // preference AND-ed with "not held by Terrain mode".
  window.pwaWeatherLayer = Object.freeze({
    setSuppressed: (reason, active) => setOverlaySuppressed('weather', reason, active),
    isSuppressed: () => modeSuppressed('weather'),
  });

  // The Micro regions row owns ``regions-line``/``regions-label`` — the
  // picker flips those itself — but ``regions-fill``'s VISIBILITY is derived
  // from both rows (it is dropped only when neither is on), so this IIFE has
  // to hear about an L4 flip too. ``overlayState.l4`` is otherwise re-seeded
  // only at boot and after a basemap swap, which would leave the derivation
  // reading a stale value for the rest of the session.
  document.addEventListener('snowdesk:overlays-changed', (e) => {
    if (!e.detail || e.detail.key !== 'l4') return;
    overlayState.l4 = !!e.detail.visible;
    applyBulletinsVisibility();
  });

  // SNOW-1452: the danger fill is a wash, and the edge band starts at z9,
  // in 3-D. map_view_3d.js says when the view changes; nothing is saved
  // across it, so going flat repaints the flat values. The boot view is
  // kept in step for the moment before map_view_3d.js publishes its own.
  document.addEventListener('snowdesk:map-view-changed', (e) => {
    if (e.detail && e.detail.view) bootView = e.detail.view;
    applyBulletinsVisibility();
  });

  // Bridge for basemapPickerInit, mirroring the snowdesk:country-toggle one
  // below: the picker owns the click, this IIFE owns the state.
  //
  // The downloads half of the exclusivity is gone (SNOW-663) — raising the
  // step no longer switches the squares off, because the hatch and the infill
  // are legible together. This used to call ``choose``, the transition that
  // cleared the DOWNLOADS suppression on the user's behalf; with nothing
  // setting that reason it did nothing ``setPreference`` does not, and it has
  // been removed rather than left as a second name for one operation.
  // Suppressions are deliberately untouched here: resort-edit mode is a mode
  // the user is still in, and picking a step says what to show when it ends.
  document.addEventListener('snowdesk:bulletins-step', (e) => {
    const next = BULLETINS_CORE.nearestStep(e.detail && e.detail.step);
    bulletinsVisibility = BULLETINS_CORE.setPreference(bulletinsVisibility, next);
    overlayState.bulletins = bulletinsVisibility.preference;
    writeStorage(OVERLAY_STORAGE_KEY.bulletins, String(overlayState.bulletins));
    applyBulletinsVisibility();
    // The boundary is per-date and lazily fetched: a first enable has never
    // loaded it, and a re-enable may be holding a day the user scrubbed past
    // while it was hidden. The overlay-load handler re-reads the state
    // before making anything visible, so this is safe if the user steps back
    // to 0 before the fetch settles.
    if (next > 0) {
      document.dispatchEvent(new CustomEvent('snowdesk:overlay-load', {
        detail: { key: 'l3' },
      }));
    }
  });

  // SNOW-518: the layers menu is a live cache-state dashboard. When the user
  // returns to the tab/PWA, re-derive every dot from real cache state so the
  // dashboard reflects feeds warmed (or evicted) while we were backgrounded —
  // something the optimistic markCached path alone can't do (it only greens).
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') {
      window.pwaLayerSyncStatus?.refresh();
      // SNOW-570/SNOW-587: same rationale for the cached-tiles overlay —
      // tiles can be evicted while we're backgrounded, and a square for a
      // tile that is no longer cached is worse than no square.
      window.pwaDownloadedOverlay?.refresh();
    }
  });

  // ==== SNOW-570/SNOW-587: the downloaded-tiles overlay ====
  // (SNOW-645 took this out of the layers menu — see
  // downloadedOverlayVisible's own declaration above for why — and made it
  // a "Display on the map" switch inside the "Manage downloads" panel,
  // because a sheet that is bottom-docked and full-width on mobile would
  // otherwise cover the very squares it draws. Neither opening nor closing
  // that sheet ever touched the overlay.
  //
  // SNOW-904 puts the control back in the layers menu, as "Display
  // downloaded areas" under Basemap — the per-active-template probe that
  // made SNOW-645's ROW unusable was a sync DOT, and this row has none.
  // Nothing about the overlay changed: the bridge below is still the only
  // writer, and the preference is still persisted across reloads.)
  //
  // Answers "where is the basemap I already have?" for the whole map at
  // once, where the download roundels only ever answer it for the one
  // region you have selected.
  //
  // PROBED, NEVER STORED — literally true: every tile square is read
  // straight back out of real pinned-cache contents on every refresh, with
  // no stored record involved anywhere in the path. Eviction, a basemap
  // swap and Clear Site Data all change the answer, and all of them show
  // up here for free.
  //
  // ONE cache.keys() PASS PER BUCKET. The roundel probes a single region
  // and can afford cache.match(); this asks about every tile the user has
  // pinned, so it takes one pass over every per-area bucket's URLs
  // (pinnedBasemapCacheURLs, module scope — SNOW-586 gave every downloaded
  // area its own bucket, so "one pass" is now one pass per bucket, unioned)
  // and answers the whole map from that set
  // (pwaBasemapDownloadCore.cachedTilesFromURLs). Never call it per frame —
  // the pinned buckets together hold thousands of entries.
  //
  // THE ACTIVE BASEMAP ONLY — the roundels' own scope, and Hugo's call
  // after living with the alternative. SNOW-645 review widened this to
  // paint EVERY downloaded basemap at once, each in its own identity
  // colour, because switching from OpenFreeMap to Swisstopo emptied the
  // overlay outright and that read as data loss. The cure was worse: two
  // basemaps' squares stack over the same ground, so what the map showed
  // was neither basemap's coverage. "It should filter to the current
  // basemap, so it never overlays downloads. If you are on Swisstopo and
  // toggle on the downloads it shows Swisstopo downloads. If you then
  // switch maps it honours the toggle and shows the new map downloads."
  //
  // The emptying-out that started all this is no longer a silent one: the
  // switch is persisted and stays on across the swap, the overlay repaints
  // from the snowdesk:basemap-changed listener below, and the "Manage
  // downloads" panel lists every area under every basemap, each row naming
  // the basemap its record was written under — so an area that is not drawn
  // right now is still one tap from being accounted for.
  //
  // So this reads basemapDownloadedTemplates()
  // (static/js/map_basemap_downloads.js) for the DISTINCT tile-source sets
  // actually recorded, keeps the one matching the live style's own sources,
  // and runs cachedTilesFromURLs against that alone (still a real
  // Cache Storage read per tile — "probed, never stored" above still holds,
  // this is not a switch to painting stored record geometry). Every square
  // it paints therefore belongs to the basemap under it, which is what lets
  // the colour be one flat value per refresh rather than a per-feature
  // expression.

  // Coalesces overlapping refreshes: several of the signals below can land
  // together (a download settling also refreshes the sync dashboard, which
  // can coincide with a basemap swap), and each one is a cache scan.
  let downloadedRefreshInFlight = null;

  // True while an idle retry is already queued, so repeated unresolved
  // refreshes share one listener rather than stacking.
  let downloadedStyleRetryPending = false;

  /**
   * Re-run the refresh on the next MapLibre idle — i.e. once the style has
   * settled.
   *
   * @returns {void}
   */
  const _refreshDownloadedWhenStyleSettles = () => {
    if (downloadedStyleRetryPending) return;
    downloadedStyleRetryPending = true;
    map.once('idle', () => {
      downloadedStyleRetryPending = false;
      refreshDownloadedOverlay();
    });
  };

  /**
   * Re-derive which of the ACTIVE basemap's tiles are cached, and paint the
   * overlay. Areas downloaded under any other basemap are not drawn — see
   * the block comment above.
   *
   * A no-op while the overlay is switched off: nothing is on screen to be
   * wrong, and the work is a cache scan per template. Every path that turns
   * it back on (window.pwaDownloadedOverlay.show()) refreshes first, so it
   * can never be revealed holding a stale answer.
   *
   * @returns {Promise<void>}
   */
  const refreshDownloadedOverlay = () => {
    if (!downloadedOverlayVisible) return Promise.resolve();
    if (downloadedRefreshInFlight) return downloadedRefreshInFlight;
    downloadedRefreshInFlight = (async () => {
      const core = self.pwaBasemapDownloadCore;
      if (!core || !map.isStyleLoaded() || !map.getSource('cached-tiles')) {
        // No settled style, or installRegionsLayers hasn't reached this
        // pair yet, means no reliable read yet — leave whatever is painted
        // alone rather than clearing it, and come back on the next
        // MapLibre idle. Same "can't tell yet ≠ not cached" distinction the
        // download roundels' own probe makes.
        _refreshDownloadedWhenStyleSettles();
        return;
      }
      const activeSources = activeBasemapTileSources(map);
      if (!activeSources) {
        // The style is settled (guarded above) but declares no vector tile
        // sources — SNOW-483's inline fallback style, swapped in when the
        // basemap's own style document can't be fetched. There is no basemap
        // on screen, so there is no "current basemap" to filter to, and
        // squares drawn here would be attributed to a basemap that is not
        // being rendered.
        //
        // Reachable while downloads exist: every download pins the style
        // document of the basemap it ran under, so a user offline on a
        // basemap they HAVE downloaded still gets a real style and real
        // squares. It is the other case — offline, having switched to a
        // basemap they never downloaded under — that lands here, and under
        // this overlay's rule the answer for that basemap is "nothing"
        // either way. The "Manage downloads" panel still accounts for every
        // area, on every basemap, offline included.
        const emptySource = map.getSource('cached-tiles');
        if (emptySource) emptySource.setData({ type: 'FeatureCollection', features: [] });
        return;
      }
      const [cached, templates] = await Promise.all([
        pinnedBasemapCacheURLs(),
        basemapDownloadedTemplates(),
      ]);

      // ONE cachedTilesFromURLs pass, against the ACTIVE basemap's template
      // alone. Still a real Cache Storage read per tile, never a read of
      // stored record geometry (see the block comment above).
      //
      // `basemapDownloadedTemplates()` returns every downloaded basemap's
      // tile sources; the ones that are not on screen are dropped here
      // rather than in that reader, which several other callers share.
      const activeKey = activeBasemapKey();
      // SNOW-843: source SETS are compared, not template strings — see
      // `pwaBasemapDownloadCore.tileSourcesKey`.
      const activeSourcesKey = core.tileSourcesKey(activeSources);

      // SNOW-857: every downloaded basemap's tiles, not just the active
      // one's — and this REVERSES SNOW-645, which is why the reasoning is
      // written out rather than left to a ticket number.
      //
      // SNOW-645 removed the per-feature `basemapKey` expression that used
      // to live here, on Hugo's instruction, quoted a few hundred lines
      // above: "it should filter to the current basemap, so it never
      // overlays downloads." Its reasoning was that "two basemaps' squares
      // over the same ground is a picture of nothing anyone asked for."
      //
      // That reasoning holds for two FILLS. It does not hold for a fill and
      // an OUTLINE, which is a different mark answering a different
      // question — and the download roundel has answered it that way since
      // the same ticket: a solid identity-coloured disc for "downloaded for
      // this basemap", a hollow ring in the OTHER basemap's colour for
      // "downloaded, but not usable here" (static/css/map.css's
      // 'other-basemap' block spells the three-way language out). The
      // overlay was the one surface that could not say the third thing, so
      // switching basemap read as data loss. It mirrors the roundel now.
      //
      // Cost, stated rather than assumed: the `continue` this replaces
      // skipped `cachedTilesFromURLs` for every non-active basemap, so one
      // walk of the pinned URL set ran per refresh; now one runs per
      // DOWNLOADED basemap. `basemapDownloadedTemplates()` only ever
      // returns basemaps that actually have areas, so that is 1–2 in
      // practice and 5 for someone who has downloaded under every basemap
      // in the picker. Left as separate walks deliberately: collapsing them
      // into one would mean widening `cachedTilesFromURLs` to take several
      // source specs at once, which every other caller would then have to
      // be re-read against, for a saving on a path that runs on basemap
      // change, eviction and download completion — not per frame.
      const features = [];
      // The active basemap's own tiles, keyed, because they are also the
      // suppression set below.
      const activeTiles = new Set();
      for (const { tileSources } of templates) {
        if (core.tileSourcesKey(tileSources) !== activeSourcesKey) continue;
        for (const tile of core.cachedTilesFromURLs(tileSources, cached, CACHED_TILES_ZOOM)) {
          activeTiles.add(`${tile.z}/${tile.x}/${tile.y}`);
          features.push({
            type: 'Feature',
            properties: { basemapKey: activeKey || '', here: true },
            geometry: core.bboxPolygon(core.tileBounds(tile.z, tile.x, tile.y)),
          });
        }
      }
      // Then every OTHER basemap's, minus anything the active one already
      // covers. An outline meaning "downloaded for another map" drawn over
      // ground that is downloaded for THIS one says the opposite of what it
      // means, and the two marks would be stacked on the same square edges
      // with nothing to separate them.
      for (const { tileSources, basemapKey } of templates) {
        if (core.tileSourcesKey(tileSources) === activeSourcesKey) continue;
        for (const tile of core.cachedTilesFromURLs(tileSources, cached, CACHED_TILES_ZOOM)) {
          const key = `${tile.z}/${tile.x}/${tile.y}`;
          if (activeTiles.has(key)) continue;
          features.push({
            type: 'Feature',
            // A record written before SNOW-645 has no key of its own; ''
            // reaches the `match` expression's default rather than a wrong
            // basemap's colour — "downloaded elsewhere, unnamed".
            properties: { basemapKey: basemapKey || '', here: false },
            geometry: core.bboxPolygon(core.tileBounds(tile.z, tile.x, tile.y)),
          });
        }
      }

      // Re-applied on EVERY refresh, not only when installRegionsLayers
      // happens to have (re)created the layers this call: a basemap switch
      // normally does force a full re-add (setStyle wipes every custom
      // layer), but this call is also the one show()/hide() and a settling
      // download themselves trigger — with no re-add — and relying on
      // re-add alone would leave an already-installed pair of layers
      // painted in the colour of the basemap that was active at the LAST
      // refresh.
      if (map.getLayer('cached-tiles-fill')) {
        // A `fill-pattern` naming an image the style is not holding paints
        // nothing at all, so the image comes first.
        ensureHatchImage(activeKey);
        map.setPaintProperty('cached-tiles-fill', 'fill-pattern', hatchImageId(activeKey));
        // SNOW-857: the HATCH is the active basemap's mark alone. The other
        // basemaps' tiles are in the same source and get the outline only —
        // filtering here rather than splitting the source keeps one
        // `setData` and one geometry per tile.
        map.setFilter('cached-tiles-fill', ['==', ['get', 'here'], true]);
      }
      if (map.getLayer('cached-tiles-line')) {
        // SNOW-857: coloured per feature again — the expression SNOW-645
        // removed, restored because there is more than one answer on screen
        // once other basemaps' downloads are drawn. Each outline takes the
        // identity colour of the basemap it was DOWNLOADED under, matching
        // the roundel's 'other-basemap' ring (which is likewise keyed on the
        // other basemap, not the active one) — colouring them all in the
        // active basemap's colour would say they belong to the map on
        // screen, which is the one thing they do not.
        //
        // Built here rather than written as a static expression because
        // MapLibre paint values cannot reference a CSS custom property:
        // `basemapIdentityColour` reads the live token off the document, so
        // the match has to be assembled from resolved colours each refresh.
        const outlineColour = ['match', ['get', 'basemapKey']];
        const seenKeys = new Set();
        for (const { basemapKey } of templates) {
          if (!basemapKey || seenKeys.has(basemapKey)) continue;
          seenKeys.add(basemapKey);
          outlineColour.push(basemapKey, basemapIdentityColour(basemapKey));
        }
        // The default arm, which a `match` requires and which a keyless
        // record (pre-SNOW-645, no basemap named) legitimately reaches.
        outlineColour.push(basemapIdentityColour(activeKey));
        // A `match` with no arms is invalid, so a single-basemap device
        // keeps the flat colour it had before this ticket.
        const lineColour = seenKeys.size ? outlineColour : basemapIdentityColour(activeKey);
        map.setPaintProperty('cached-tiles-line', 'line-color', lineColour);
        // The elsewhere outlines take the SAME expression: it is keyed on
        // each feature's own `basemapKey`, so one expression answers for
        // both layers and they cannot disagree about a colour.
        if (map.getLayer('cached-tiles-line-elsewhere')) {
          map.setPaintProperty('cached-tiles-line-elsewhere', 'line-color', lineColour);
        }
      }

      const tileSource = map.getSource('cached-tiles');
      if (tileSource) {
        tileSource.setData({ type: 'FeatureCollection', features: features });
      }
    })().catch(() => {}).finally(() => {
      downloadedRefreshInFlight = null;
    });
    return downloadedRefreshInFlight;
  };

  /**
   * Broadcast a change in the downloaded-areas overlay's visibility.
   *
   * The layers menu's own row is not the only thing that can change this —
   * placement focus clears every app layer off the map, and an untouched
   * preference follows the connection — so the row has to move rather than
   * sit there claiming a state the map does not have. The picker owns that
   * DOM, so it listens for this instead of this IIFE reaching into it.
   *
   * @returns {void}
   */
  const announceDownloadedOverlay = () => {
    document.dispatchEvent(new CustomEvent('snowdesk:downloaded-overlay-changed', {
      detail: { visible: downloadedOverlayVisible },
    }));
    syncCoverageLegend();
    announceOverlayVisibility();
  };

  /**
   * Show the legend card's coverage key while the overlay is drawn
   * (SNOW-857).
   *
   * Driven from this IIFE rather than by a listener on
   * ``snowdesk:downloaded-overlay-changed``, because this IIFE owns the
   * flag and a second reader would be free to disagree with it — the same
   * reason the sheet's switch reads ``isEnabled()`` rather than keeping a
   * flag of its own.
   *
   * Called at boot as well as on every change: the overlay can now start
   * visible without anyone touching it (a reader who opens the map already
   * offline), and a key that only appeared when something CHANGED would
   * miss exactly that case.
   *
   * ``hidden`` rather than a class, matching the attribution section it
   * sits beside. A missing element is not an error — this partial is
   * embedded on pages that carry no legend.
   *
   * @returns {void}
   */
  function syncCoverageLegend() {
    const section = document.getElementById('map-coverage-section');
    if (section) section.hidden = !downloadedOverlayVisible;
  }

  /**
   * Switch the overlay on and (re)probe it. Called only from
   * window.pwaDownloadedOverlay.show() — see that export for callers.
   *
   * SNOW-656 made this the point where the choropleth yielded: two
   * translucent fills over the same polygons were unreadable together, so
   * showing the squares suppressed the infill. That exclusivity is GONE —
   * the squares are a diagonal hatch now (see ``buildHatchImage``), an
   * annotation the danger colour reads through rather than a second tint
   * competing with it, so the two coexist and neither toggle touches the
   * other's state. Both remain independently switchable, which is what the
   * user asked for: "which days are dangerous" and "which areas do I have
   * offline" are different questions and can be on screen at once.
   *
   * Visibility is bound to the overlay itself and NOT to the sheet's
   * open/closed lifecycle — closing the sheet calls nothing, so the squares
   * survive a dismissal (the sheet covers them on mobile). SNOW-656 also
   * stopped open() calling show(); that stays, since opening a sheet should
   * not repaint the map on its own.
   *
   * The choice is persisted here and restored at boot, the same as the other
   * three panel switches — see downloadedOverlayVisible's own declaration.
   *
   * @returns {Promise<void>}
   */
  /**
   * Paint (or unpaint) the overlay WITHOUT touching the stored preference
   * (SNOW-857).
   *
   * The split this function exists for: ``show()``/``hide()`` below both
   * persist, because a user flicking the switch is stating a preference.
   * The connectivity rule must not, because a preference the app wrote on
   * the user's behalf is indistinguishable from one they set — and the
   * first time the network came back it would have silently converted
   * "never touched" into "explicitly off", which is the one state that
   * stops the rule ever firing again.
   *
   * @param {boolean} visible
   * @returns {Promise<void>} Resolves once a newly-shown overlay has
   *   probed; immediately when hiding (nothing on screen to be wrong).
   */
  const paintDownloadedOverlay = (visible) => {
    downloadedOverlayVisible = visible;
    for (const id of ['cached-tiles-fill', 'cached-tiles-line', 'cached-tiles-line-elsewhere']) {
      if (map.getLayer(id)) {
        map.setLayoutProperty(id, 'visibility', visible ? 'visible' : 'none');
      }
    }
    announceDownloadedOverlay();
    return visible ? refreshDownloadedOverlay() : Promise.resolve();
  };

  const showDownloadedOverlay = () => {
    downloadedOverlayPreference = 'true';
    writeStorage(OVERLAY_STORAGE_KEY.downloads, 'true');
    return paintDownloadedOverlay(true);
  };

  /**
   * Switch the overlay off. No re-probe needed — hidden means nothing on
   * screen to be wrong, same as the toggle-off branch this replaces.
   *
   * Nothing to unsuppress any more: the Bulletins layers were never touched
   * on the way in, so the choropleth is already at whatever step the user
   * chose.
   *
   * @returns {void}
   */
  const hideDownloadedOverlay = () => {
    downloadedOverlayPreference = 'false';
    writeStorage(OVERLAY_STORAGE_KEY.downloads, 'false');
    paintDownloadedOverlay(false);
  };

  // SNOW-857: follow the connection, but only for a reader who has never
  // touched the switch. An explicit choice — either way — outranks this
  // and is never overwritten; see `downloadedOverlayShouldPaint`.
  //
  // Bound here rather than inside `refreshDownloadedOverlay`'s existing
  // listeners because this changes WHETHER the overlay is painted, not
  // what it holds. A no-op when the answer has not moved, so the ordinary
  // interface flap of a phone in a valley does not repaint the map or
  // re-announce a state nothing changed.
  document.addEventListener('snowdesk:connectivity-changed', () => {
    const next = downloadedOverlayShouldPaint();
    if (next !== downloadedOverlayVisible) paintDownloadedOverlay(next);
  });

  // SNOW-857: and once at boot, for the reader who opens the map already
  // offline. The layers install with the right visibility from
  // `downloadedOverlayVisible` directly, so the map itself is correct
  // without this — it is the legend key that would otherwise stay hidden
  // over an overlay nobody switched on and nobody can explain.
  syncCoverageLegend();

  // The tile set can change under a switched-on overlay — a lazy country
  // load brings regions whose download state has never been probed, and a
  // basemap swap changes which template is the active one, which is now
  // exactly what decides WHICH downloads are drawn. The swap listener is
  // therefore load-bearing rather than housekeeping: it is what makes the
  // switch survive a basemap change and come back showing the new basemap's
  // areas. (setStyle also re-adds the source geometry empty, so a refresh
  // would be needed to repopulate it either way.)
  document.addEventListener('snowdesk:basemap-changed', () => refreshDownloadedOverlay());
  document.addEventListener('snowdesk:regions-loaded', () => refreshDownloadedOverlay());

  // The download controls call this when a run settles, alongside their
  // pwaLayerSyncStatus.refresh() — the tiles it just fetched should appear
  // without the sheet being reopened. Exposed the same way pwaLayerSyncStatus
  // is, because those controls live in sibling IIFEs.
  //
  // SNOW-645 review (Hugo's second call — the first version of this bridge
  // bound visibility to the sheet being OPEN, full stop; that made the
  // overlay unreachable on mobile, where the sheet is bottom-docked and
  // full-width, covering the very squares it would have drawn): neither
  // opening nor closing the sheet touches the overlay any more. The layers
  // menu's "Display downloaded areas" row is the only caller of
  // show()/hide() (SNOW-904; it was the panel's own switch before that),
  // and what it sets is a PERSISTED preference — switch it on, look at the
  // map, come back tomorrow and it is still on. Both reads below are
  // functions, not plain frozen properties, since what they answer changes
  // after this object is built.
  //
  // SNOW-658 review: ``isVisible()`` reads the SQUARES, not the flag that
  // asked for them — see the isVisible/isEnabled note beside the two
  // panel-driven bridges below for why the pair exists. The flag and the
  // paint agree everywhere show()/hide() are the only writers, which was the
  // whole of this overlay's life until placement focus (which clears every
  // app layer off the map without touching any bridge). They also disagree,
  // legitimately, while the overlay is on and the active basemap has no
  // downloads: the row reads ON (the preference took) over an empty
  // source. ``isEnabled()`` publishes the flag itself, which is what the
  // layers menu's "Display downloaded areas" row seeds its ``aria-checked``
  // from on every render (SNOW-904 — the in-sheet switch this used to name
  // is gone, along with the other three).
  window.pwaDownloadedOverlay = Object.freeze({
    refresh: refreshDownloadedOverlay,
    show: showDownloadedOverlay,
    hide: hideDownloadedOverlay,
    isVisible: () => layerPainted('cached-tiles-fill'),
    isEnabled: () => downloadedOverlayVisible,
  });

  // SNOW-1185: the Boundaries section's "Show unsupported regions" row. Not a
  // layer of its own — the same three micro-region layers, with or without
  // the regions no provider has ever rated — so showing it is a re-filter,
  // never a fetch: ``covered`` already rides on every feature.
  const setUnsupportedRegionsShown = (shown) => {
    writeStorage(OVERLAY_STORAGE_KEY.unsupported, String(shown));
    overlayState.unsupported = shown;
    applyCountryFilters();
  };
  window.pwaUnsupportedRegions = Object.freeze({
    show: () => setUnsupportedRegionsShown(true),
    hide: () => setUnsupportedRegionsShown(false),
    isEnabled: () => overlayState.unsupported,
  });

  // ==== The user-data overlays, driven from the layers menu ====
  //
  // SNOW-658 moved Favourites and Community reports out of the layers menu and
  // onto a switch in the panel each roundel opens, so the callers were
  // favourites.js and report.js. SNOW-904 reversed that: all four switches
  // went and the menu became the only control, so the caller is once again
  // map_basemap_picker.js, routing a row click through the frozen bridges
  // published below. The two-capsule control column put a "Show on the map"
  // switch back in each panel, but it drives its layer by clicking the menu
  // row (static/js/map_panel_overlay_switch.js), so the picker stays the
  // caller of show()/hide() for both controls in the ordinary case.
  //
  // The bridges are what the picker calls rather than the storage write and
  // the lazy-load dispatch directly, because being INSIDE this IIFE they also
  // announce visibility to the roundels' overlay state — an effect the picker
  // cannot reach across the boundary, and which a row that only wrote
  // localStorage would silently drop. (They recomputed SNOW-499's
  // favourited-resort exclusion too, until SNOW-1229 drew a pinned resort as
  // a blue resort dot, which no favourites toggle touches.)
  //
  // All four preferences persist, downloads included since SNOW-857 — though
  // that one is a TRI-STATE read raw at :490, where an untouched key means
  // "follow the connection" rather than "off". Nothing here may write it at
  // seed time.

  /**
   * Show a panel-driven overlay: persist the preference, then hand off to the
   * lazy-load path, which fetches the GeoJSON (first enable only), installs
   * the layers and makes them visible.
   *
   * @param {string} key - ``'favourites'`` or ``'community_reports'``.
   * @returns {void}
   */
  const showPanelOverlay = (key) => {
    // First: the overlay-load handler re-reads this persisted value before it
    // paints (SNOW-493), so a write after the dispatch would be read too late.
    writeStorage(OVERLAY_STORAGE_KEY[key], 'true');
    overlayState[key] = true;
    document.dispatchEvent(new CustomEvent('snowdesk:overlay-load', {
      detail: { key },
    }));
    // SNOW-658 review: nothing is painted yet — the handler above sets
    // visibility a microtask later at the earliest — so this announcement
    // says "asked for, not drawn", and the one at the end of that handler
    // says "drawn" (or, on a failed fetch, "still not drawn"). Both are
    // wanted: the pair is what makes an overlay that never arrives
    // distinguishable from one that has.
    announceOverlayVisibility();
  };

  /**
   * Hide a panel-driven overlay: persist the preference and drop every layer
   * it owns. No fetch and no re-probe — hidden means there is nothing on
   * screen to be wrong, the same reasoning ``hideDownloadedOverlay`` carries.
   *
   * @param {string} key - ``'favourites'`` or ``'community_reports'``.
   * @returns {void}
   */
  const hidePanelOverlay = (key) => {
    writeStorage(OVERLAY_STORAGE_KEY[key], 'false');
    overlayState[key] = false;
    for (const layerId of OVERLAY_LAYERS[key]) {
      if (map.getLayer(layerId)) {
        map.setLayoutProperty(layerId, 'visibility', 'none');
      }
    }
    announceOverlayVisibility();
  };

  // ==== A panel wrote to the server, so the layer behind it is stale ====
  //
  // The three UGC overlays are the user's own data drawn twice — once as
  // rows in a panel, once as features on the map — and only ONE of the two
  // was kept current after a write. Delete a route or a field observation
  // from its panel and the row went, while the line or the flag stayed on
  // the map until the page was reloaded; upload a route and the panel
  // listed it while the map did not draw it.
  //
  // ``snowdesk:favourites-changed`` already existed for the third
  // (SNOW-414), so the fix is that shape twice over rather than a new
  // mechanism: each panel announces that ITS data moved, and this file
  // decides what that costs the map. The panels stay ignorant of sources,
  // caches and layer ids, which is the same division ``pwaRowFocus`` and
  // the overlay bridges already draw.
  //
  // Downloads is deliberately absent: its areas are device state rather
  // than server state, and ``window.pwaDownloadedOverlay.refresh()`` — a
  // Cache Storage re-probe, not a fetch — is already called on every path
  // that adds or evicts one.

  /**
   * Re-read one panel overlay's payload from the server and repaint it.
   *
   * Gated on ``overlayLoaded[key]``, which is the difference between a
   * refresh and a load: an overlay the user has never enabled has no
   * source to setData and must not be installed here, because installing
   * is what ``ensureOverlayLoaded`` does when they ask for it — and it
   * will fetch this same URL then. The gate is NOT ``overlayState[key]``:
   * a hidden-but-loaded overlay keeps its layers and its cache, and
   * skipping it would leave the stale copy to be revealed by the next
   * show() (which short-circuits on ``overlayLoaded``).
   *
   * Write-through to the offline overlay cache mirrors ``_loadOverlay``'s,
   * and for the same reason: a deletion the user made online must not come
   * back the next time the map reads that key offline.
   *
   * Failure is silent. The write it follows has already been reported by
   * the panel that made it, and a refetch that cannot land leaves the map
   * showing what it showed a moment ago — stale, but not wrong about
   * anything it claims to know.
   *
   * **Resolves to whether a payload was actually applied** (SNOW-910).
   * It swallows its own failures — a refetch that cannot land leaves the
   * map showing what it showed a moment ago — so "the promise settled" is
   * NOT the same as "the server answered", and a caller that needs the
   * difference has to be told. `confirmRouteWrite` is that caller: it
   * clears an unconfirmed write only on a true here, and a false is what
   * keeps the signal up for a later retry.
   *
   * Community reports take their own path (``fetchCommunityReports``),
   * because their URL depends on the map's day (SNOW-1290).
   *
   * @param {string} key - ``'routes'`` or ``'community_reports'``.
   * @returns {Promise<boolean>} True when fresh data was applied.
   */
  const refreshPanelOverlay = (key) => {
    if (!overlayLoaded[key]) return Promise.resolve(false);
    if (key === 'community_reports') return fetchCommunityReports();
    const url = ROUTES_URL;
    if (!url) return Promise.resolve(false);
    return fetch(url)
      .then((r) => {
        // SNOW-1230: a 403 from routes:geojson means this visitor holds no
        // routes any more — a signed-out visitor whose only pending share
        // (the example route, dropped as its walkthrough ends) has gone —
        // so the answer is none, not the error body drawn as data. Any
        // other failure leaves the map as it was.
        if (key === 'routes' && r.status === 403) {
          return { type: 'FeatureCollection', features: [] };
        }
        if (!r.ok) throw new Error(`overlay refresh: ${r.status}`);
        return r.json();
      })
      .then((data) => {
        if (!data) return false;
        window.pwaMapOverlayCache?.putOverlay(key, data);
        if (key === 'routes') {
          routesGeojsonCache = data;
          // SEVEN sources, not one: the lines, the derived start/finish
          // points, the legs, the slope-class segments, the transitions,
          // the lift rides and the risk marks (see installRoutesLayer).
          // Refreshing only the first would leave a deleted route's flag
          // standing on the map, its legs drawn along a track that is no
          // longer there, and its marks on ground nothing is drawn across.
          map.getSource('routes')?.setData(routesSourceData(data));
          map.getSource('route-endpoints')?.setData(routeEndpointsFor(data));
          map.getSource('route-legs')?.setData(routeLegsFor(data));
          map.getSource('routes-slopes')?.setData(routeSlopesFor(data));
          map.getSource('route-transitions')?.setData(routeTransitionsFor(data));
          map.getSource('route-lifts')?.setData(routeLiftsFor(data));
          refreshRouteRisk();
          // An upload is the one way the key's condition changes with no
          // visibility event behind it: the overlay was already on and
          // already drawn, and the route that just landed is the first
          // one with legs.
          syncRouteLegLegend();
          // SNOW-1077: the same reason, for the zoom control's route-slopes
          // tick — the first route landing turns its gate on.
          document.dispatchEvent(new CustomEvent('snowdesk:zoom-gates-changed'));
          // SNOW-1731: and the key, which names the kinds drawn.
          syncLineKey();
        }
        return true;
      })
      .catch(() => false);
  };

  // SNOW-910: how long after an upload or a claim the map re-reads the
  // routes feed to pick the colouring up.
  //
  // In production the sampler is a queued task, so ``create_route`` returns
  // while ``slope_samples`` is still null: the refresh the upload triggers
  // reads an uncoloured record and draws the flat line, and the worker's
  // later save reaches no client. Without this, the route a user has just
  // uploaded stays uncoloured until a full page reload — on the one path
  // every new user takes first, which is where the feature would look
  // broken.
  //
  // SNOW-1017 took the colouring off the map — a route draws as its legs
  // whether or not it is sampled — and SNOW-1019 took the record's last
  // marks (passages, fall-line arrows) off it too. The refetch
  // still matters: the rail's slope bands, bank ribbon and passage bars,
  // and the map's cursor, all read the record it brings.
  //
  // Twenty seconds is a judgement about a queued task on a shared worker
  // for a track of a few hundred samples, not a measurement.
  const SLOPE_REFETCH_DELAY_MS = 20000;
  let slopeRefetchTimer = null;

  // How many writes have put a route on the server this session, and how
  // many of those a returned network read has covered. A write is
  // UNCONFIRMED while the first number leads the second.
  //
  // A COUNTER, not a boolean, and that is the whole point. The rule is
  // that a write is confirmed only by a network read ISSUED AFTER IT, and
  // a boolean cannot express "after": two writes can be in flight at once,
  // and the earlier one's read — which was issued before the later write
  // and cannot possibly see it — would clear a shared flag on success and
  // strand the later write with no retry. Five bugs on this mechanism all
  // reduce to consuming a signal against something that could not answer
  // for it; a read is now credited with exactly the writes that existed
  // when it went out, and with none that followed.
  let routeWriteSeq = 0;
  let routeConfirmedSeq = 0;

  /**
   * Whether some write is still waiting to be seen by a network read.
   *
   * @returns {boolean} True while a write is unconfirmed.
   */
  const routeWritePending = () => routeWriteSeq > routeConfirmedSeq;

  /**
   * Credit a returned read with every write made before it was issued.
   *
   * @param {number} seq `routeWriteSeq` as it stood when the read went out.
   * @param {boolean} applied Whether the read actually applied a payload.
   *   `refreshPanelOverlay` swallows its own failures, so a settled promise
   *   is NOT a served request and only this says which it was.
   * @returns {void}
   */
  const creditRouteRead = (seq, applied) => {
    if (!applied) return;
    if (seq > routeConfirmedSeq) routeConfirmedSeq = seq;
    scheduleSlopeRefetch();
  };

  /**
   * Ask the server about an unconfirmed write, and judge that answer.
   *
   * The only path that advances `routeConfirmedSeq` other than a write's
   * own refresh. Callers never decide whether their payload is good
   * enough — `_loadOverlay`'s can predate the write or come from the
   * offline cache — they hand the question here.
   *
   * @returns {void}
   */
  const confirmRouteWrite = () => {
    if (!routeWritePending() || !overlayLoaded.routes) return;
    const seq = routeWriteSeq;
    refreshPanelOverlay('routes')
      .then((applied) => creditRouteRead(seq, applied))
      // Offline, or the origin refused. Nothing is credited, so the
      // reconnect below — or the next write, or the next overlay load —
      // asks again. Nothing is drawn wrongly meanwhile; the route is
      // simply not there yet.
      .catch(() => {});
  };

  // The retry that makes an uncredited write worth tracking. An enable
  // served from the offline cache installs a payload written before the
  // write, so the route can be missing from the map entirely — and
  // nothing refreshes an already-loaded overlay, so without this it
  // stayed missing until a page reload. Inert unless a write is actually
  // outstanding, which is the common case by far.
  window.addEventListener('online', confirmRouteWrite);

  /**
   * Re-read the routes feed ONCE, later, for a route sampled after upload.
   *
   * One shot, never a poll: a worker that is merely busy must not become a
   * stream of requests, and the next page load reads the record anyway. A
   * second call while one is pending is ignored for the same reason.
   *
   * Scoped by its caller to the writes that put a route on the server —
   * an upload or a claim — and that matters as much as the delay: a
   * legacy route the backfill never reached is unsampled on every load,
   * and scheduling off that alone would cost a pointless refetch on every
   * visit for the rest of its life.
   *
   * Under ``ImmediateBackend`` — dev, test AND staging — the sample is
   * already stored by the time the upload's response returns, so the
   * payload read here carries its `slope`, nothing is scheduled, and this
   * whole path is inert. Harmless: it costs one array scan.
   *
   * @returns {void}
   */
  const scheduleSlopeRefetch = () => {
    if (slopeRefetchTimer) return;
    // Judged on the payload alone, and on the CURRENT one: each caller
    // reaches here from its own settled refresh, so the cache it reads is
    // the answer to its own fetch. No shared signal is consulted or
    // cleared, which is what makes two overlapping writes independent.
    const features = (routesGeojsonCache && routesGeojsonCache.features) || [];
    const anyUnsampled = features.some(
      (f) => f && f.properties && !f.properties.pending && !f.properties.slope,
    );
    // SNOW-994: a ride whose kind the map is still being asked for is the
    // same wait — the lookup lands a moment after the upload.
    const anyLiftsPending = features.some(
      (f) => f && f.properties && f.properties.lifts_pending,
    );
    if (!anyUnsampled && !anyLiftsPending) return;
    slopeRefetchTimer = setTimeout(() => {
      slopeRefetchTimer = null;
      // Twenty seconds is long enough for the overlay to have been torn
      // down or the style replaced underneath it. Both read the same way
      // from here — there is no source left to write to — and the next
      // enable fetches this URL itself.
      if (!overlayLoaded.routes || !map.getSource('route-legs')) return;
      refreshPanelOverlay('routes');
    }, SLOPE_REFETCH_DELAY_MS);
  };

  // SNOW-752: these two bound inside the boot handler for their whole life,
  // which is a bind point that does not always come — ``load`` waits on the
  // first complete render, so a basemap style that fails to load (offline
  // with nothing cached, or an unreachable tile origin) means it never fires
  // and every listener inside it is silently never registered. The favourites
  // LAYER does not depend on that handler — ``snowdesk:overlay-load`` installs
  // it from IIFE level — so the map would draw pins it then had no way to
  // update. Moved here beside the two below so all three write-listeners bind
  // the same way, and none of them depends on a render.
  // SNOW-414: favourites.js dispatches this after a successful
  // create/rename/delete so the map's own pin layer reflects the change
  // without a full page reload. Installs the layer first if this is the
  // very first favourite the user has ever saved (overlayLoaded.favourites
  // is only true once ensureOverlayLoaded('favourites') has run, which
  // requires at least one prior fetch — install here covers the case
  // where an ineligible-at-boot state doesn't apply, since the toggle
  // itself is eligible-gated).
  document.addEventListener('snowdesk:favourites-changed', () => {
    if (!FAVOURITES_ELIGIBLE || !FAVOURITES_URL) return;
    fetch(FAVOURITES_URL).then(r => r.json()).then((fc) => {
      // Authoritative server state replaces the whole collection — this is
      // what drops any optimistic ``pending`` feature once the real pin
      // lands (SNOW-479). Keep the cache in sync so a subsequent optimistic
      // append starts from current truth.
      favouritesGeojsonCache = fc;
      // The server's word on every resort starred offline: confirmed ones
      // are in ``fc``, and one whose mutation failed for good is not.
      pendingResortSlugs = [];
      // SNOW-499: recompute before installFavouritesLayer's own call so a
      // resort favourited/unfavourited elsewhere (e.g. the place sheet's
      // star) is reflected on its resort dot as soon as this refetch
      // lands, regardless of which branch below runs.
      syncFavouritedResortIds(fc);
      const source = map.getSource('favourites');
      if (source) {
        source.setData(fc);
      } else {
        installFavouritesLayer(fc);
        overlayLoaded.favourites = true;
      }
    }).catch(() => {});
  });

  // SNOW-479: favourites.js dispatches this the instant an offline (or
  // online) create is enqueued on the mutation queue, so the saved pin is
  // visible immediately without waiting for the queued POST to replay. We
  // append a synthetic ``pending`` feature (no uuid) to the current
  // collection and setData; installing the layer first if this is the user's
  // very first favourite. The pending pin is replaced by the authoritative
  // server pin when the queue drains and re-dispatches
  // snowdesk:favourites-changed above (or dropped there on a permanent
  // failure). Renders at half opacity via the favourites-pin icon-opacity
  // expression.
  document.addEventListener('snowdesk:favourite-pending', (event) => {
    if (!FAVOURITES_ELIGIBLE) return;
    const detail = (event && event.detail) || {};
    // SNOW-1229: a starred resort is drawn as a blue resort dot, not a
    // pending star — so it turns blue at once, offline too, and the refetch
    // once the queue drains confirms it.
    if (detail.resortSlug) {
      if (!pendingResortSlugs.includes(detail.resortSlug)) {
        pendingResortSlugs = pendingResortSlugs.concat([detail.resortSlug]);
      }
      if (!favouritedResortIds.includes(detail.resortSlug)) {
        favouritedResortIds = favouritedResortIds.concat([detail.resortSlug]);
        applyResortPinFilter();
        ensureResortsFeed();
      }
      announceFavouritedResorts();
      return;
    }
    const lat = Number(detail.lat);
    const lon = Number(detail.lon);
    if (Number.isNaN(lat) || Number.isNaN(lon)) return;

    const feature = {
      type: 'Feature',
      geometry: { type: 'Point', coordinates: [lon, lat] },
      properties: { name: detail.name || '', pending: true },
    };
    const base =
      favouritesGeojsonCache && Array.isArray(favouritesGeojsonCache.features)
        ? favouritesGeojsonCache.features
        : [];
    favouritesGeojsonCache = {
      type: 'FeatureCollection',
      features: base.concat([feature]),
    };

    const source = map.getSource('favourites');
    if (source) {
      source.setData(favouritesGeojsonCache);
    } else {
      installFavouritesLayer(favouritesGeojsonCache);
      overlayLoaded.favourites = true;
    }
  });

  // Bound at IIFE level rather than inside the boot handler — a style that
  // never loads must not cost the map its ability to notice a write, and
  // every identifier these two touch is declared above.
  document.addEventListener('snowdesk:routes-changed', (event) => {
    // SNOW-910: the one-shot re-read is armed by the two writes
    // that PUT A ROUTE ON THE SERVER — an upload and a claim — and by
    // neither of the two that do not. A rename and a delete raise the same
    // announcement and can never produce a route about to gain a record,
    // so arming off them would cost a pointless refetch.
    //
    // The claim was excluded until SNOW-910, on the reasoning that it
    // copies the sharer's record and so arrives already coloured. It does
    // — EXCEPT when it beats the sharer's own sampling task, which the
    // link makes possible from the moment it is minted: the copy then
    // inherits null and ``claim_route_share`` samples it, exactly as an
    // upload is sampled. Same race, same cure.
    const detail = (event && event.detail) || {};
    // SNOW-1536: an edit clears the route's terrain and queues a new walk,
    // so it may gain a slope record too.
    const mayGainSlope = !!(detail.uploaded || detail.claimed || detail.edited);
    const refreshed = refreshPanelOverlay('routes');
    latestRoutesRead = refreshed;
    if (mayGainSlope) {
      routeWriteSeq += 1;
      // Captured now, so this read is credited with THIS write and never
      // with one that follows it.
      const seq = routeWriteSeq;
      // When the overlay is loaded, the refresh above was issued after
      // this write and so can answer for it; reuse it rather than firing
      // a second. When it is not, that call did nothing, and the write
      // waits for `_loadOverlay` — which hands the question to
      // `confirmRouteWrite` rather than judging its own payload.
      if (overlayLoaded.routes) {
        refreshed
          .then((applied) => creditRouteRead(seq, applied))
          .catch(() => {});
      }
    }
  });
  // SNOW-1731: a trip renamed, deleted, given a recording or added to
  // another (static/js/trips_panel.js's snowdesk:trips-changed, or a GPX
  // uploaded from its sheet): its line may change kind or go, and the route
  // it was planned from may come back. Both feeds are read again.
  // SNOW-1742: the trip lines are read again when either Routes or Your
  // season has them on the map.
  const refreshLines = () => {
    if (!overlayLoaded.routes && !overlayLoaded.your_season) return;
    loadTripLines();
    refreshPanelOverlay('routes');
  };
  document.addEventListener('snowdesk:trips-changed', refreshLines);
  document.addEventListener('trip-line-changed', refreshLines);
  /**
   * Re-read the routes drawn offline from the mutation queue and redraw
   * the routes source with them (SNOW-1262). Only those still waiting: a
   * save the server refused is listed in the routes panel with its reason,
   * and drawing it as a route would claim it exists.
   *
   * @returns {Promise<void>}
   */
  const refreshQueuedRoutes = async () => {
    const queue = window.pwaMutationQueue;
    if (!queue || !queue.list) return;
    const rows = await queue.list({ kind: 'route-create' });
    const features = [];
    for (const row of rows) {
      if (row.status === 'failed') continue;
      let body = null;
      try {
        body = JSON.parse(row.body);
      } catch (_err) {
        body = null;
      }
      if (!body || !Array.isArray(body.points) || body.points.length < 2) continue;
      features.push({
        type: 'Feature',
        geometry: { type: 'LineString', coordinates: body.points },
        properties: { queued: true, queued_key: row.idempotency_key, name: body.name || '' },
      });
    }
    queuedRouteFeatures = features;
    if (routesGeojsonCache) map.getSource('routes')?.setData(routesSourceData(routesGeojsonCache));
  };
  refreshQueuedRoutes().catch(() => {});
  document.addEventListener('pwa:mutation-queue-changed', () => {
    refreshQueuedRoutes().catch(() => {});
  });

  document.addEventListener('snowdesk:reports-changed', () => {
    refreshPanelOverlay('community_reports');
  });

  // SNOW-1290: the layer follows the map's day. Two steps, both deferred
  // past this event so ``currentDisplayedDate`` is already the new day
  // whatever order the listeners were registered in:
  //   1. at once, re-stamp what is held against the new day — the pins
  //      never show one day's states on another, and a day inside the
  //      held window is right immediately;
  //   2. after the scrub settles, fetch that day. Playback commits several
  //      days a second, and the debounce collapses a run into one request.
  const COMMUNITY_REPORTS_DAY_DELAY_MS = 300;
  let communityReportsDayTimer = null;
  document.addEventListener('snowdesk:date-changed', () => {
    if (!overlayLoaded.community_reports) return;
    setTimeout(() => {
      const payload = communityReportsForDay();
      if (!payload) return;
      communityReportsGeojsonCache = stampCommunityReports(payload);
      map.getSource('community-reports')?.setData(communityReportsGeojsonCache);
    }, 0);
    clearTimeout(communityReportsDayTimer);
    communityReportsDayTimer = setTimeout(fetchCommunityReports, COMMUNITY_REPORTS_DAY_DELAY_MS);
  });

  // ==== SNOW-658 review: isVisible() means PAINT, isEnabled() means INTENT ====
  //
  // All four bridges (SNOW-687 added routes) answer two different questions,
  // and conflating them was the defect this pair of methods removes. ``isVisible()`` is "these layers
  // are drawn on the map right now" — read off MapLibre, never off a flag.
  // ``isEnabled()`` is "the user asked for this overlay" — the persisted
  // preference, which is what decides what to restore at boot and what the
  // panel switch shows as its own checked state on open. All four are
  // persisted now; downloads was the session-scoped exception until its
  // switch was found to forget across a reload.
  //
  // The two can legitimately disagree, and the case they disagree in is the
  // one that matters: enable favourites offline with nothing cached and the
  // switch reads ON (the preference took) while the roundel's overlay state
  // stays off (nothing was drawn). That is not a glitch to paper over — it is
  // the only way the user can see that their request has not reached the
  // map. A roundel announcing "shown" over a blank map would be the same
  // defect class as a sync dot claiming a layer is cached when it isn't.
  //
  // So: status indicators (the roundel's data-overlay-shown and composed
  // label) read isVisible(); controls that state what the user asked for
  // (the layers-menu rows and the panel switches) read isEnabled().

  // SNOW-1318: the reader's pinned resorts, read-only, for the place
  // sheet's Save star. The sheet's body names nobody — one copy serves
  // every reader, and a download keeps it for offline — so the star is
  // painted from the favourites feed this module already holds, which
  // works offline from the overlay cache. ``stateFor`` is null until a
  // feed has been read (the star stays a disabled outline); ``load`` asks
  // for one when nothing has. A change is announced as
  // ``snowdesk:favourited-resorts-changed``.
  window.pwaFavouritedResorts = Object.freeze({
    /** @returns {boolean} Whether this reader can save a resort at all. */
    eligible: () => FAVOURITES_ELIGIBLE && !!FAVOURITES_URL,
    /**
     * @param {string} slug
     * @returns {?{favourited: boolean, uuid: string}} ``uuid`` is "" for a
     *   save still queued; null while no feed has been read.
     */
    stateFor: (slug) => {
      const pending = pendingResortSlugs.includes(slug);
      if (favouritesFeedProps === null) return pending ? { favourited: true, uuid: '' } : null;
      const saved = favouritesFeedProps.find((props) => props.resort_slug === slug);
      if (saved) return { favourited: true, uuid: String(saved.uuid || '') };
      return { favourited: pending, uuid: '' };
    },
    /** @returns {Promise<void>} Settles once a feed has been asked for. */
    load: () => loadFavouritesFeed(),
  });

  window.pwaFavouritesOverlay = Object.freeze({
    show() {
      showPanelOverlay('favourites');
      window.pwaTelemetry?.emit('map.favourite.overlay_toggled', { visible: true });
    },
    hide() {
      hidePanelOverlay('favourites');
      window.pwaTelemetry?.emit('map.favourite.overlay_toggled', { visible: false });
    },
    isVisible: () => panelOverlayPainted('favourites'),
    isEnabled: () => !!overlayState.favourites,
  });

  window.pwaCommunityReportsOverlay = Object.freeze({
    show() {
      showPanelOverlay('community_reports');
      window.pwaTelemetry?.emit('map.community_reports.overlay_toggled', {
        visible: true,
      });
    },
    hide() {
      hidePanelOverlay('community_reports');
      window.pwaTelemetry?.emit('map.community_reports.overlay_toggled', {
        visible: false,
      });
    },
    isVisible: () => panelOverlayPainted('community_reports'),
    isEnabled: () => !!overlayState.community_reports,
    // SNOW-1586: the observations are the day's, so Conditions off holds
    // them — the weather's suppression shape. isEnabled() stays the
    // reader's choice (the menu's tick and the reports panel's switch read
    // it); the install asks overlayDrawn for its first visibility.
    setSuppressed: (reason, active) => setOverlaySuppressed('community_reports', reason, active),
    isSuppressed: () => modeSuppressed('community_reports'),
  });

  // SNOW-687: the fourth bridge, and the same shape as the three above —
  // ``showPanelOverlay``/``hidePanelOverlay`` needed no edit to take a new
  // key, since their only key-specific branch is the favourites
  // resort-exclusion recompute. Read by static/js/routes.js (the panel
  // switch, via isEnabled) and by static/js/map_roundel_overlay_state.js
  // (the roundel's overlay state, via isVisible) — see the block above for
  // why those
  // two are different questions.
  window.pwaRoutesOverlay = Object.freeze({
    show() {
      showPanelOverlay('routes');
      window.pwaTelemetry?.emit('map.route.overlay_toggled', { visible: true });
    },
    hide() {
      hidePanelOverlay('routes');
      window.pwaTelemetry?.emit('map.route.overlay_toggled', { visible: false });
    },
    isVisible: () => panelOverlayPainted('routes'),
    isEnabled: () => !!overlayState.routes,
  });

  // SNOW-1742: Your season, the reader's recordings on the date row's day,
  // a tick in the layers menu's Conditions group. The observations' shape:
  // show/hide write the reader's choice and nothing else (never Routes'),
  // and Conditions off holds it through setSuppressed, never through the
  // preference. Each re-applies the day's filter and the key.
  window.pwaYourSeasonLayer = Object.freeze({
    show() {
      if (!TRIP_LINES_URL) return;
      showPanelOverlay('your_season');
      syncRecordedDay();
    },
    hide() {
      hidePanelOverlay('your_season');
      syncRecordedDay();
    },
    isVisible: () => panelOverlayPainted('your_season'),
    isEnabled: () => !!overlayState.your_season,
    setSuppressed: (reason, active) => {
      setOverlaySuppressed('your_season', reason, active);
      syncRecordedDay();
    },
    isSuppressed: () => modeSuppressed('your_season'),
  });

  // ==== SNOW-1077: the zoom-gated layers, for the zoom control ====
  //
  // Some features work only at certain zooms, and the zoom control's
  // flyout (static/js/map_zoom_control.js) names each one at its level on
  // the scale, in bold once the camera is where it works. One entry per
  // gated feature, so a fourth is a line here and a label in the
  // control's strings template, and nothing else.
  //
  // Every gate is named whether or not the feature is switched on: the
  // scale says where each one becomes available, which is what a reader
  // who switched one on and saw nothing needs to know (Hugo, 18 Oct).
  //
  //   region_select — a tap selects a region at REGION_SELECT_MAXZOOM
  //     (z10) and below; the one gate that holds UP TO its zoom (`upTo`)
  //     rather than from it.
  //   terrain_filter — the terrain overlay draws from
  //     TERRAIN_CORE.DRAW_MIN_ZOOM (z11; its 256 px tiles start at z12), in either of its modes (the filter
  //     and SNOW-1073's slope colouring share the tiles and the switch).
  //   route_slopes — a route's core switches from leg colours to slope
  //     classes at ROUTE_SLOPE_MINZOOM (z14).
  //   ski_routes — SAC's summits and tours from SKI_TOURING_MINZOOM (z9).
  //     Named only on a page that has the layers.
  //   rest_zones — FOEN's wildlife rest zones from REST_ZONES_MINZOOM
  //     (z10, SNOW-1384), on the same pages as ski_routes.
  //   problem_terrain — the bulletin's problem slopes from
  //     TERRAIN_CORE.DRAW_MIN_ZOOM (z11), with Steep terrain (SNOW-1421: its
  //     row moved to the menu's first level, so it carries the gate too).
  //     Named only on a page that has the layer, behind the map_modes flag
  //     that moved the row.
  // rest_zones_core.js's MINZOOM, which loads after this file and so cannot
  // be read here; tests/js/test_map_rest_zone_tap.js holds the two equal.
  const REST_ZONES_MINZOOM = 10;
  const ZOOM_GATES = Object.freeze([
    Object.freeze({ key: 'region_select', zoom: REGION_SELECT_MAXZOOM, upTo: true }),
    ...(SKI_ROUTES_ELIGIBLE ? [Object.freeze({ key: 'ski_routes', zoom: SKI_TOURING_MINZOOM })] : []),
    ...(SKI_ROUTES_ELIGIBLE ? [Object.freeze({ key: 'rest_zones', zoom: REST_ZONES_MINZOOM })] : []),
    Object.freeze({ key: 'terrain_filter', zoom: TERRAIN_CORE ? TERRAIN_CORE.DRAW_MIN_ZOOM : 11 }),
    ...(PROBLEM_TERRAIN_ENABLED && MAP_MODES_ENABLED && TERRAIN_CORE
      ? [Object.freeze({ key: 'problem_terrain', zoom: TERRAIN_CORE.DRAW_MIN_ZOOM })]
      : []),
    Object.freeze({ key: 'route_slopes', zoom: ROUTE_SLOPE_MINZOOM }),
  ]);

  window.pwaZoomGates = Object.freeze({
    /**
     * Every zoom-gated feature the zoom control names.
     *
     * @returns {Array<{key: string, zoom: number, upTo: boolean}>}
     */
    list: () => ZOOM_GATES.map((gate) => ({
      key: gate.key,
      zoom: gateZoom(gate.key, gate.zoom),
      upTo: !!gate.upTo,
    })),
    /**
     * Move gates for the staff "Tune the overlays" panel
     * (map_layer_tuning.js): a key's number is its zoom, null its own
     * again. The danger fill's drop-out under problem terrain is synced,
     * and the zoom control and the layers menu redraw on
     * snowdesk:zoom-gates-changed.
     *
     * @param {Record<string, ?number>} zooms
     * @returns {void}
     */
    tune: (zooms) => {
      for (const [key, zoom] of Object.entries(zooms || {})) {
        if (typeof zoom === 'number' && Number.isFinite(zoom)) zoomGateOverrides.set(key, zoom);
        else zoomGateOverrides.delete(key);
      }
      if (BULLETIN_TERRAIN_ELIGIBLE) syncBulletinTerrainFill();
      document.dispatchEvent(new CustomEvent('snowdesk:zoom-gates-changed'));
    },
  });

  // The day's level the map is painting for one region (2026-10-19), read
  // back from the feature state the choropleth writes, so the phone region
  // sheet can show it in its peek before its body arrives. Null when the
  // region is not loaded, or the day has no rating for it yet.
  window.pwaRegionLevel = Object.freeze({
    /**
     * @param {string} regionId e.g. "CH-4115".
     * @returns {?string} "low" … "very_high", or null.
     */
    forRegion: (regionId) => {
      const feature = FEATURE_BY_REGION_ID[regionId];
      if (!feature || feature.id == null || !map.getSource('regions')) return null;
      const rating = map.getFeatureState({ source: 'regions', id: feature.id }).rating;
      return rating && rating !== 'no_rating' ? rating : null;
    },
  });


  // ==== SNOW-803: ``?panel=<name>`` opens a sheet with nothing selected ====
  //
  // The three account list pages became permanent redirects to the map
  // with the matching sheet open (docs/decisions/two-documents-and-a-map.md).
  // Only item-specific deep links existed before — ``?favourite=<uuid>``
  // and ``?route_share=<token>``; this is the sheet-level one. Consumed
  // the way ``consumeFavouriteDeepLink`` is, read once and stripped from
  // the address bar, so a refetch or a shared URL does not reopen a sheet
  // nobody asked for.
  //
  // Each sheet module exposes ``open()`` on a frozen ``window.pwa*Sheet``
  // bridge — its roundel's own open path, which goes through
  // MapSheet.attach's registration with window.pwaMapOverlays. So an open
  // from here closes whatever else is up, exactly as a tap would; a path
  // that skipped the registry would be two overlays open at once.
  //
  // The bridges are assigned by other deferred scripts. In map.html the
  // surfaces' tags precede map.js, so they exist by now; a page that
  // orders them the other way is covered by the DOMContentLoaded fallback,
  // by which point every deferred script has run.
  const PANEL_SHEET_BRIDGES = {
    favourites: () => window.pwaFavouritesSheet,
    routes: () => window.pwaRoutesSheet,
    reports: () => window.pwaReportSheet,
    // SNOW-1141: the network menu's "Download again", on an area whose tiles
    // this device no longer holds — the re-download is in this sheet.
    // SNOW-1518: the sheet is Saved › Downloads, so it opens as that tab.
    downloads: () => window.pwaSavedPanel && { open: () => window.pwaSavedPanel.switchTo('downloads') },
  };

  /**
   * Read ``?panel=`` and strip it from the address bar in one step.
   *
   * @returns {?string} The requested sheet name, or null when there is none.
   */
  const consumePanelDeepLink = () => {
    const params = new URLSearchParams(location.search);
    const name = params.get('panel');
    if (!name) return null;
    params.delete('panel');
    const query = params.toString();
    history.replaceState(
      null,
      '',
      location.pathname + (query ? `?${query}` : '') + location.hash,
    );
    return name;
  };

  /**
   * Honour a ``/?panel=favourites|routes|reports|downloads`` arrival.
   *
   * Silent for a name no sheet answers to: the parameter is consumed
   * either way, and the map opens as it otherwise would.
   *
   * @returns {void}
   */
  const openPanelDeepLink = () => {
    const name = consumePanelDeepLink();
    // Own-property check, not a bare index: the name is whatever the URL
    // says, and ``PANEL_SHEET_BRIDGES['constructor']`` is a function too.
    if (!name || !Object.hasOwn(PANEL_SHEET_BRIDGES, name)) return;
    const bridge = PANEL_SHEET_BRIDGES[name]();
    if (!bridge) return;
    bridge.open();
  };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', openPanelDeepLink, { once: true });
  } else {
    openPanelDeepLink();
  }

  // ==== The camera, for a panel row that names a place ====
  //
  // Hugo: "For routes, resorts, and observations, clicking on the name of an
  // item should zoom in to it." Each of those three panels lives in its own
  // IIFE with no access to ``map`` — ``map.js`` declares it with ``const``
  // inside this one, so it is not a window property and a panel could not
  // reach it even by name (the class of miss ``tox -e js-globals-lint``
  // exists to catch). This is the bridge they call instead, and it is
  // deliberately the SMALLEST one that answers the question: move the
  // camera to a coordinate. It knows nothing about routes, favourites or
  // observations, so a fifth surface with a place in it needs no edit here.
  //
  // WHY IT TAKES A COORDINATE AND NOT A UUID. The obvious alternative is
  // ``focus(uuid)`` per overlay, looking the feature up in the collection
  // the layer was installed from, the way ``openFavouriteDeepLink`` does.
  // Two things rule it out. The community-reports feed carries no row
  // uuid — it is anonymised server-side (apps/public/api.py), and adding
  // the owner's identifier to a public payload to serve their own panel is
  // the wrong trade. (Its ``submission`` (SNOW-1290) names a report, not a
  // row the owner's panel holds.) And a uuid lookup can only answer once the overlay's
  // source has loaded, so every caller would need the deep link's
  // wait-for-``sourcedata`` dance for a camera move that does not depend on
  // it. The rows are server-rendered from the owner's own data and already
  // know where their item is; passing that through is both simpler and the
  // only thing that works for all three.
  //
  // The overlay is a separate concern and stays with the caller: each panel
  // already holds its own ``pwa*Overlay`` bridge and turns it on before
  // calling here, so nothing about which layers are drawn leaks into a
  // camera API.

  // Close enough to read one pin against its surroundings. Past the
  // favourite-label minzoom (8) so a pin arrives named, past the L4
  // boundary minzoom (8.5) so it sits visibly inside its danger-rated
  // region, and past the resort-label minzoom (10) so the places around it
  // name themselves too. Tighter than this fills the viewport with terrain
  // and drops every one of those cues. Shared with the
  // ``/map/?favourite=<uuid>`` deep link, which framed a pin first and set
  // the number.
  const POINT_FOCUS_ZOOM = 11;

  // Compute the lng/lat bounding box of a GeoJSON Polygon or MultiPolygon.
  // MapLibre's fitBounds takes [[west, south], [east, north]].
  //
  // Module scope since SNOW-811: the region popup's own fits used it from a
  // nested block, and `pwaMapFocus.region()` below needs the same answer for
  // a downloads row naming a region. One definition, two scopes — a second
  // copy is how the popup's framing and the panel's would come to disagree
  // about where a region is.
  //
  // SNOW-924 moved the walk itself into `basemap_download_core.js`, where
  // the rest of the pure geometry lives and where the area-content
  // resolver needs the same answer. What is left here is the shape
  // adapter: the core speaks the flat `[w, s, e, n]` used throughout that
  // file, MapLibre's `fitBounds` wants the nested pair. The inline
  // fallback mirrors the idiom the scrubber uses for its own core — a
  // transient load failure should cost a fit, not throw.
  const featureBBox = (feature) => {
    const core = self.pwaBasemapDownloadCore;
    const flat = core && core.featureBBox
      ? core.featureBBox(feature)
      : null;
    if (flat) return [[flat[0], flat[1]], [flat[2], flat[3]]];
    const coords = feature.geometry.type === 'Polygon'
      ? feature.geometry.coordinates
      : feature.geometry.coordinates.flat();  // MultiPolygon → concat rings
    let w = Infinity, s = Infinity, e = -Infinity, n = -Infinity;
    for (const ring of coords) {
      for (const [lng, lat] of ring) {
        if (lng < w) w = lng;
        if (lng > e) e = lng;
        if (lat < s) s = lat;
        if (lat > n) n = lat;
      }
    }
    return [[w, s], [e, n]];
  };

  // How far in a REGION's fit is allowed to go.
  //
  // SNOW-972: named, and named for regions, because it is a fact about a
  // micro-region rather than about fitting. A region is tens of kilometres
  // across, so a cap keeps a tap on one from diving to street level; the
  // same cap on a 1 km route is what stopped that route ever reaching a
  // legible size. Ten is the value every region fit has always used.
  const REGION_FIT_MAX_ZOOM = 10;

  // The padding every bounds fit on this page starts from. A little more
  // at the top, where the search pill sits.
  const FIT_PADDING = Object.freeze({ top: 60, right: 40, bottom: 40, left: 40 });

  // No single edge of a fit's padding may take more than this share of the
  // canvas (SNOW-973). MapLibre throws outright when the padding exceeds
  // the canvas, and a padding that merely swallows most of it frames the
  // route into a strip — a tall sheet on a short phone reaches both. Two
  // opposite edges capped here always leave a fifth of the map to fit into.
  const MAX_FIT_PADDING_FRACTION = 0.4;

  /**
   * Reserve `want` pixels along one edge of a fit's padding, in place.
   *
   * Caps BOTH the edge being reserved and the one opposite it, so the pair
   * can never add up to more than the canvas — a 900px sheet over a 700px
   * map degrades to a usable fit rather than to a MapLibre exception.
   *
   * @param {{top: number, right: number, bottom: number, left: number}} padding
   *   The padding object, mutated.
   * @param {string} edge The edge the overlay covers.
   * @param {string} opposite The edge facing it.
   * @param {number} want Pixels the overlay wants, before the cap.
   * @param {number} extent The canvas dimension `edge` is measured along.
   * @returns {void}
   */
  const reserveFitEdge = (padding, edge, opposite, want, extent) => {
    const cap = Math.max(0, Math.floor(extent * MAX_FIT_PADDING_FRACTION));
    padding[edge] = Math.min(padding[edge] + Math.max(0, Math.round(want)), cap);
    padding[opposite] = Math.min(padding[opposite], cap);
  };

  /**
   * Fit padding that frames a route into the map the route panel leaves
   * visible.
   *
   * SNOW-1018, pinned top-left since SNOW-1068: a route framed without the
   * panel would have its upper end drawn behind the profile of that same
   * route. The reservation is MEASURED — the panel's height depends on how
   * its title wraps at this width — as the panel's bottom edge below the
   * canvas's top, beyond the padding the top already has. Measured once,
   * right after the panel opens. The whole width is reserved, not the
   * panel's 400 px: a north-to-south tour reads top to bottom under it.
   *
   * This replaced SNOW-973's `paddingClearing`, which reserved the route
   * detail sheet instead. A tap stopped opening that sheet with SNOW-1018,
   * and SNOW-1095 removed it, so there is no sheet to frame around.
   *
   * @returns {{top: number, right: number, bottom: number, left: number}}
   */
  const paddingClearingRail = () => {
    const padding = { ...FIT_PADDING };
    const container = map && map.getContainer ? map.getContainer() : null;
    if (!container) return padding;
    const canvas = container.getBoundingClientRect();
    if (!(canvas.height > 0)) return padding;
    // SNOW-1230: the example walkthrough's bar is reserved with whatever it
    // sits against. Under the panel on a desktop, and along the top of the
    // map on a phone (SNOW-1244), it widens the top's reservation; were it
    // ever to lap onto the phone's sheet, it would widen the foot's. Each
    // edge goes through reserveFitEdge, so the pair stays under the canvas.
    const guide = exampleGuideBox();
    let panelBottom = routePanelBottom(canvas);
    // SNOW-1099: the phone's route sheet covers the foot instead.
    let sheetTop = routeSheetTop();
    if (guide && sheetTop !== null && guide.bottom > sheetTop) {
      sheetTop = Math.min(sheetTop, guide.top);
    } else if (guide) {
      panelBottom = Math.max(panelBottom === null ? 0 : panelBottom, guide.bottom - canvas.top);
    }
    if (panelBottom !== null) {
      reserveFitEdge(padding, 'top', 'bottom', panelBottom - padding.top, canvas.height);
    }
    if (sheetTop !== null) {
      reserveFitEdge(padding, 'bottom', 'top', canvas.bottom - sheetTop - padding.bottom, canvas.height);
    }
    return padding;
  };

  /**
   * Take the camera's own padding off a fit's padding, edge by edge.
   *
   * For fitBounds only. easeTo's `padding` REPLACES the camera's rather
   * than adding to it, so an easeTo (showPoint) takes paddingClearingRail's
   * full reservation.
   *
   * MapLibre's fitBounds fits into the canvas less the camera's padding
   * AND the fit's, so an edge both reserve is reserved twice. On a phone
   * map_sheet.js pads the camera's foot by the route sheet's lift once
   * the sheet rests, and paddingClearingRail measures the same sheet: the
   * first route opened framed correctly only because its sheet was still
   * sliding in, and every route picked after it, with the sheet already
   * up, was fitted into half the room it had, zoomed far out and pushed
   * off-centre (Hugo, 2026-10-31). Answering the room left beyond the
   * camera's padding makes the result the same whether the sheet has
   * settled or not. Each edge keeps at least the fit's own margin: the
   * reservation was capped at a share of the canvas (reserveFitEdge), so
   * a tall sheet's capped reservation can be smaller than the camera's
   * padding for it, and the line still wants its margin above the sheet.
   *
   * @param {{top: number, right: number, bottom: number, left: number}} padding
   *   The full reservation, measured from the canvas's edges.
   * @returns {{top: number, right: number, bottom: number, left: number}}
   */
  const beyondCameraPadding = (padding) => {
    const camera = map && typeof map.getPadding === 'function' ? map.getPadding() : null;
    if (!camera) return padding;
    const out = { ...padding };
    for (const edge of ['top', 'right', 'bottom', 'left']) {
      out[edge] = Math.max(FIT_PADDING[edge], out[edge] - (Number(camera[edge]) || 0));
    }
    return out;
  };

  /**
   * Fit padding that frames a region beside the open region sheet.
   *
   * SNOW-1173: a region picked from search selects it, which opens the
   * region sheet, and then frames it. On a desktop that sheet is the inset
   * panel down the map's left side (on its right until 2026-10-21), so the
   * fit reserves its width — measured, from the canvas's left to the
   * panel's right edge — or the region would come to rest half under the
   * sheet describing it. Either side is measured, so the fit follows the
   * panel wherever the stylesheet docks it. A phone's sheet is a bottom
   * sheet across the width, whose camera padding map_sheet.js already
   * owns, so a sheet docked on neither side reserves nothing here.
   *
   * @returns {{top: number, right: number, bottom: number, left: number}}
   */
  const paddingClearingRegionSheet = () => {
    const padding = { ...FIT_PADDING };
    const sheet = document.getElementById('region-sheet');
    const container = map && map.getContainer ? map.getContainer() : null;
    if (!sheet || sheet.hidden || !container) return padding;
    const canvas = container.getBoundingClientRect();
    const box = sheet.getBoundingClientRect();
    if (!(canvas.width > 0) || !(box.width > 0)) return padding;
    // Docked on whichever side it sits nearer. A phone's sheet is inset
    // equally from both, so it is docked on neither.
    const leftGap = Math.round(box.left - canvas.left);
    const rightGap = Math.round(canvas.right - box.right);
    if (leftGap < rightGap) {
      reserveFitEdge(padding, 'left', 'right', box.right - canvas.left, canvas.width);
    } else if (rightGap < leftGap) {
      reserveFitEdge(padding, 'right', 'left', canvas.right - box.left, canvas.width);
    }
    return padding;
  };

  // The fit behind both `bounds` and `region` below. A module-scope
  // function rather than one bridge method calling another through `this`:
  // a caller that destructures the frozen bridge (`const { region } =
  // window.pwaMapFocus`) would lose `this` and take the method with it.
  //
  // `maxZoom` is the CALLER's to decide and there is deliberately no
  // default: the two callers frame different kinds of thing at different
  // scales, and a default here would silently hand one of them the
  // other's answer — which is the defect SNOW-972 fixed.
  // NO RESERVATION HERE, deliberately (SNOW-973). `activateRoute`'s
  // own fit reserves the space its rail takes (SNOW-1018), and this one
  // does not, because the panel a row was pressed in is already CLOSED by
  // the time the camera moves — step 2 of static/js/row_focus.js, which
  // dismisses the panel before calling this bridge. There is nothing
  // docked over the map to frame around, and padding for a surface that
  // is not on screen would push the route off-centre for no one.
  //
  // The one exception is `padding`, which only `region` passes: a search
  // pick opens the region sheet BEFORE it frames the region (SNOW-1173),
  // so that fit has a panel on screen to clear.
  const focusBounds = (bbox, maxZoom, padding) => {
    if (!map || !Array.isArray(bbox) || bbox.length !== 4) return;
    if (!bbox.every((n) => Number.isFinite(n))) return;
    map.fitBounds([[bbox[0], bbox[1]], [bbox[2], bbox[3]]], {
      padding: padding || { ...FIT_PADDING },
      // The key is OMITTED, not set to undefined, when no cap is given.
      // A present-but-undefined `maxZoom` leaves the behaviour to
      // MapLibre's own handling of it, which is not a thing to depend on
      // — and it makes "no cap" untestable, since the property is there
      // either way.
      ...(maxZoom === undefined ? {} : { maxZoom: maxZoom }),
      duration: 400,
    });
  };

  window.pwaMapFocus = Object.freeze({
    /**
     * Centre the map on one point.
     *
     * Zooms IN only: a viewer already closer than ``POINT_FOCUS_ZOOM`` has
     * chosen that scale, and pulling them back out to frame a pin they
     * asked to be taken to would undo it. From further out — the usual
     * case, since the panels are opened over a country-level map — this
     * lands at the readable floor above.
     *
     * @param {number} lon Longitude in WGS-84 degrees.
     * @param {number} lat Latitude in WGS-84 degrees.
     * @returns {void}
     */
    point(lon, lat) {
      if (!map || !Number.isFinite(lon) || !Number.isFinite(lat)) return;
      map.flyTo({
        center: [lon, lat],
        zoom: Math.max(map.getZoom(), POINT_FOCUS_ZOOM),
      });
    },

    /**
     * Frame a bounding box.
     *
     * No zoom floor here, and no "in only" rule: a bbox names an extent
     * rather than a place, and a long route can only be seen whole by
     * zooming out. Duration and the zoom cap — which is to say, its
     * absence — match ``activateRoute``'s own fit, so a route framed from
     * its panel row and the same route framed by a share link come to rest
     * at the same scale. That is why SNOW-972 had to uncap BOTH: fixing
     * one alone would have made the other disagree with it. (A tap that
     * opens a route lights it and leaves the camera alone, since
     * 2026-11-26.)
     *
     * SNOW-973 SPLIT THE PADDING, and only the padding. A share arrival
     * leaves the route panel pinned top-left (SNOW-1068), so that fit reserves the
     * room it takes (``paddingClearingRail`` above); a row press has already
     * dismissed its panel, so this one has nothing to frame around. The
     * two still agree on the question they answer — frame the track into
     * the map the user can actually see — and now differ on the answer
     * because the map they can see is different.
     *
     * NO ``maxZoom``, deliberately. Every caller of this bridge frames a
     * thing whose size is its own — a route, a downloaded area — and the
     * cap only ever bites on the SMALL ones, which are exactly the ones
     * that need the zoom. A region is framed by ``region`` below, which
     * keeps the cap because a region is never small.
     *
     * @param {number[]} bbox GeoJSON bbox — [west, south, east, north].
     * @returns {void}
     */
    bounds(bbox) {
      focusBounds(bbox);
    },

    /**
     * Frame one EAWS micro-region by its id (SNOW-811).
     *
     * The downloads panel's region rows are the caller. A region download
     * is recorded against a ``region_id`` and carries no geometry of its
     * own — ``reconcileAreas`` leaves its ``bbox`` null — because the
     * polygon is already on the map, in ``FEATURE_BY_REGION_ID``. So the
     * row names the region and this resolves it, rather than the record
     * growing a copy of a boundary the map is drawing anyway.
     *
     * Runs the same ``focusBounds`` fit as ``bounds`` above, so a region
     * framed from a downloads row comes to rest exactly where a custom
     * area's bbox would — and reads the same ``featureBBox`` the region
     * popup's own fits use, so the two cannot disagree about where a
     * region is.
     *
     * Returns silently for an id the map has no feature for: regions load
     * per country as the viewport moves, so a row can name a region this
     * session has not fetched. Nothing to say about it — see
     * static/js/row_focus.js on why a press that cannot be served moves
     * nothing rather than explaining itself.
     *
     * @param {string} regionId An EAWS micro-region id ("CH-4242").
     * @returns {void}
     */
    region(regionId) {
      if (!map || !regionId) return;
      const feature = FEATURE_BY_REGION_ID[regionId];
      if (!feature || !feature.geometry) return;
      const [[w, s], [e, n]] = featureBBox(feature);
      focusBounds([w, s, e, n], REGION_FIT_MAX_ZOOM, paddingClearingRegionSheet());
    },
  });

  window.pwaMapCountries = Object.freeze({
    /**
     * SNOW-931: load every country's region geometry, and wait for it.
     *
     * `FEATURE_BY_REGION_ID` is a lazily-built set, not the estate: boot
     * fetches Switzerland on the critical path and then kicks off
     * `ensureCountryLoaded` for the union of the active basemap's declared
     * countries and the enabled providers — un-awaited. Under a national
     * basemap (`swisstopo_*` declares `ch` alone, `ign_plan` `fr`) the
     * other three are never fetched at all until something toggles them.
     *
     * That is invisible to everything that READS the lookup to answer a
     * question about somewhere the user is looking, which is every other
     * caller — a region not on the client is a region not on the map, so
     * the two agree. It is not invisible to a caller asking what exists
     * inside a boundary: there, a country the client happens not to hold
     * is a silently missing answer. The offline content plan is that
     * caller, and `inside-the-boundary-is-complete.md` names under-fetching
     * as the one defect it may not have.
     *
     * ALL of them rather than the ones overlapping some rectangle: the
     * feeds are small, three of the four are usually already loaded or
     * cached, and over-fetching is free by that same contract — where a
     * table of country extents would be a second source of truth about
     * where countries are, maintained by hand, able to be wrong in the
     * direction that loses a bulletin.
     *
     * Loading is not showing. SNOW-891 separated the two so boot could
     * fetch the basemap's outlines before any provider row claimed them;
     * visibility stays with `countryMatchFilter` / `applyCountryFilters`,
     * so this changes nothing about what the map draws.
     *
     * @returns {Promise<{loaded: string[], failed: string[]}>} Which
     *   countries the client now holds and which could not be fetched.
     *   Never rejects — a caller gets a short answer it can see, rather
     *   than an exception in place of a download.
     */
    async ensureAllLoaded() {
      const results = await Promise.all(
        COUNTRY_KEYS.map((code) =>
          ensureCountryLoaded(code).then(
            () => ({ code, ok: loadedCountries.has(code) }),
            () => ({ code, ok: false }),
          ),
        ),
      );
      return {
        loaded: results.filter((r) => r.ok).map((r) => r.code),
        failed: results.filter((r) => !r.ok).map((r) => r.code),
      };
    },
  });

  // SNOW-658: all four bridges now exist, so a listener can safely be told
  // to read them. Announced HERE rather than beside the seed loop near the
  // top of this IIFE, because a listener that hears it will immediately call
  // ``isVisible()`` on all four, and three of them do not exist until the
  // lines above have run.
  //
  // SNOW-658 review: this announcement now says "nothing is drawn yet", and
  // that is the truth at parse time — no overlay layer has been installed,
  // whatever ``overlayState.favourites`` (default ON) says the user wants.
  // The rings light as each install lands, from the install functions
  // themselves. Still worth making: it settles the roundels against a live
  // read on a page where the map never finishes booting.
  announceOverlayVisibility();

  // SNOW-172: Bridge for the basemapPickerInit IIFE, which lives in a separate
  // scope and cannot reference countryState / ensureCountryLoaded directly.
  // The picker dispatches this event; we own the state mutation here.
  document.addEventListener('snowdesk:country-toggle', (e) => {
    const { code, next } = e.detail;
    countryState[code] = next;
    // SNOW-236: Mirror the mutation into module-scope COUNTRY_STATE so the
    // scrubber IIFE can read the latest state for effective-last computation.
    COUNTRY_STATE[code] = next;
    writeStorage(COUNTRY_STORAGE_KEY(code), String(next));
    // SNOW-524: show the dashboard populating. Turning a country ON fetches
    // its L1/L2/L4 + ratings, so the country row and all three tier rows go
    // grey-and-pulsing synchronously here, then green one by one from
    // ``ensureCountryLoaded`` as each response lands. This is deliberately
    // marked, not probed — an async ``refresh()`` here would race the fetches
    // it represents (see markSyncing's docstring). Turning a country OFF
    // starts no fetch, so that branch takes the ordinary re-probe, which also
    // re-greens any tier that was only grey on the dropped country's account.
    const sync = window.pwaLayerSyncStatus;
    // Only a toggle-ON that will actually fetch may paint the pending state —
    // otherwise nothing would ever arrive to green the dots and they'd pulse
    // forever. ``loadedCountries.has(code)`` means this country's feeds were
    // fetched earlier this session, so ``ensureCountryLoaded`` returns
    // immediately without calling markCached.
    const willFetch = next && !!map && !loadedCountries.has(code);
    if (willFetch) {
      // SNOW-658: the ROW's key — a grouped provider row (ALBINA) receives one
      // of these per code, and painting the same row "syncing" twice is
      // harmless and correct: it is waiting on both.
      sync?.markSyncing(overlayKeyForCountry(code));
      for (const tier of sync?.COUNTRY_SCOPED_TIER_KEYS || []) sync.markSyncing(tier);
    } else {
      // Nothing in flight — re-probe for the real state. On toggle-OFF this
      // also re-greens any tier that was grey only on the dropped country's
      // account; on a re-enable of an already-loaded country it confirms the
      // feeds are still cached.
      sync?.refresh();
    }
    if (map) {
      if (next) {
        // SNOW-891: a country's feeds can already be loaded before its
        // provider row is switched on — boot loads every country the basemap
        // OUTLINES, whether or not a provider row claims it, so on the global
        // basemap all four are in ``loadedCountries`` from the start.
        // ``ensureCountryLoaded`` then returns immediately, and its paint is
        // part of the load it just skipped, so the regions the filter has
        // only now revealed would sit grey until the next date change. Run
        // the ratings leg on its own instead — the same call that load would
        // have made. It memoises the payload per country, so a row switched
        // off and on again repaints from what the session already holds
        // rather than re-fetching the season.
        //
        // SNOW-957: since boot skips the ratings of a country no provider
        // claims, this call is now the ONLY fetch of them for such a
        // country, not a repaint of a payload boot already holds. It runs
        // whatever the load did: a switch made while the boundary-only boot
        // load was still in flight joins that load, which fetched no
        // ratings, and would otherwise leave the country grey. When the load
        // fetched them itself, ``COUNTRY_RATINGS`` makes this a repaint. The
        // dot is re-probed once they land, because the refresh above ran
        // before.
        ensureCountryLoaded(code, { userInitiated: true }).then(async () => {
          applyCountryFilters();
          if (await loadCountryRatings(code)) sync?.refresh();
        }).catch(() => {});
      } else {
        applyCountryFilters();
      }
    }
  });

  // SNOW-891: the boundary outlines follow the ACTIVE BASEMAP, so a swap can
  // ask for geometry this session never fetched — opening on swisstopo and
  // moving to OpenFreeMap needs three countries whose features are not in any
  // cache yet. The ``styledata`` re-install handler already re-runs
  // ``applyCountryFilters`` before dispatching this event, and by then the
  // picker has written the new row's ``aria-checked``, so the FILTER half is
  // correct on arrival; this listener owns the FETCH half, re-filtering as
  // each country's features are merged in.
  //
  // Deliberately NOT ``userInitiated``: the user asked for a basemap, not for
  // a country, so a failed feed must not fire ``ensureCountryLoaded``'s
  // group-atomic revert and switch a bulletin provider off. It re-probes the
  // dots and leaves the preference alone, which is the boot path's posture.
  document.addEventListener('snowdesk:basemap-changed', () => {
    for (const code of boundaryCountryCodes()) {
      if (loadedCountries.has(code)) continue;
      ensureCountryLoaded(code, { boundaryOnly: !countryState[code] }).then(() => {
        applyCountryFilters();
      }).catch(() => {});
    }
  });

  // Most recent date the choropleth is showing — seeded from the ``?d=`` on
  // the URL, falling back to today (SNOW-793), then kept in sync by every
  // ``snowdesk:date-changed`` event.
  // Hoisted to outer-IIFE scope so the date-changed listener below can be
  // registered synchronously (before the map's 'load' event fires), making
  // it active in environments where the map never loads (e.g. Playwright
  // offline headless tests).
  let currentDisplayedDate = readDisplayDate();
  displayedDateDeclared = true;
  const explainerLink = document.getElementById('map-explainer-link');
  const syncExplainerLink = () => {
    if (!explainerLink) return;
    const url = new URL(explainerLink.href, window.location.href);
    if (currentDisplayedDate) url.searchParams.set('d', currentDisplayedDate);
    else url.searchParams.delete('d');
    explainerLink.href = url.href;
  };
  syncExplainerLink();

  // SNOW-47: keep currentDisplayedDate in sync as the scrubber commits new
  // dates or timelapse frames advance. Registered at outer-IIFE scope so this
  // listener is active in headless test environments where MapLibre's 'load'
  // event never fires.
  document.addEventListener('snowdesk:date-changed', (e) => {
    currentDisplayedDate = (e.detail && e.detail.date) || null;
    syncExplainerLink();
  });

  // SNOW-1742: the day's recordings, drawn for the day just committed —
  // a pick, ‹ ›, or each frame of ▶ (map_timelapse.js announces every
  // frame). Registered after the listener above, so the day is already
  // the new one. A mode change re-applies them too.
  document.addEventListener('snowdesk:date-changed', () => {
    syncRecordedDay();
  });
  document.addEventListener('snowdesk:map-mode-changed', () => {
    syncRecordedDay();
  });

  // SNOW-323: When the scrubber commits to a date (drag release, each
  // playback frame, keyboard step), blank the boundary and schedule a
  // settle-debounced fetch for that day. Playback fires this per frame, so
  // the debounce collapses a run of frames into a single fetch once motion
  // stops — the boundary is only ever drawn for a day the user rests on.
  // Also skipped while the boundary is hidden — refetching it per scrubbed
  // date would be pure network cost for nothing on screen.
  //
  // SNOW-656: that used to read L4's localStorage key directly, on the
  // reasoning that the picker writes it on every click while ``overlayState``
  // is only refreshed on a toggle-ON. The Bulletins row has no such gap:
  // every transition goes through ``bulletinsVisibility``, which is the live
  // state (and the only thing that knows about suppression — a boundary
  // hidden because the downloads overlay is on must not be refetched either).
  //
  // SNOW-660: a commit can now carry ``date: null`` — the scrubber's popstate
  // handler dispatches one when a back step lands on a URL with no ``?d=``,
  // i.e. back to "no day asked for". That has to BLANK the boundary rather
  // than return early and leave the previous day's outline sitting over a
  // choropleth that has just been cleared.
  document.addEventListener('snowdesk:date-changed', (e) => {
    if (!overlayLoaded.l3) return;
    if (!BULLETINS_CORE.isEffective(bulletinsVisibility)) return;
    const dk = (e.detail && e.detail.date) || null;
    if (!dk) {
      blankGroupings();
      return;
    }
    scheduleGroupingsForDate(dk);
  });

  // SNOW-761: re-project the weather overlay for the newly committed date.
  // No fetch — the payload already holds the whole forecast window, so a
  // date change is an in-memory transform (map_weather_core.js) and a
  // setData call. Registered unconditionally: refreshWeatherSourceData
  // no-ops until the layer exists.
  //
  // ``currentDisplayedDate`` is updated by the listener registered above,
  // and listeners fire in registration order, so it is already the new date
  // by the time this one runs.
  document.addEventListener('snowdesk:date-changed', () => {
    refreshWeatherSourceData();
  });

  // SNOW-761: the cluster-to-lowest collapse is zoom-dependent, so zooming
  // has to re-derive which station stands for each cluster. `moveend`
  // rather than `zoom`: the collapse walks every feature, and running it on
  // each frame of a pinch would do that work sixty times a second for a
  // picture nobody sees until the gesture ends.
  map.on('moveend', () => {
    refreshWeatherSourceData();
  });

  // SNOW-323: While the user is actively dragging the thumb, the scrubber
  // emits a continuous stream of preview dates (no commit). Blank the
  // boundary and cancel any pending fetch so a stale outline never lingers
  // mid-drag; the fetch is (re)scheduled by the date-changed commit on release.
  document.addEventListener('snowdesk:date-preview', () => {
    if (!overlayLoaded.l3) return;
    if (groupingsSettleTimer) {
      clearTimeout(groupingsSettleTimer);
      groupingsSettleTimer = null;
    }
    blankGroupings();
  });

  /**
   * Run ``boot`` once, as soon as the first style document has loaded.
   *
   * The boot used to wait for MapLibre's ``load``, which fires only once
   * every basemap tile in view has loaded and the first complete frame has
   * drawn — swisstopo's vector tiles, the OSM ground past the border and the
   * contours traced on the device beyond it (SNOW-1533) included. Only then
   * did the regions source go on the map, so the choropleth was always the
   * last thing to appear: the basemap finished, and a moment later the
   * danger colours popped in over it.
   *
   * ``style.load`` fires when the style document is parsed and its layers
   * exist, which is all ``addSource`` / ``addLayer`` need. The regions
   * GeoJSON and the day's ratings are preloaded from the page head, so by
   * then they have usually landed, and the choropleth tiles alongside the
   * basemap instead of after it. Nothing in the boot needs the basemap's
   * tiles: an ESRI basemap has always booted on an empty placeholder style
   * whose ``load`` fires at once, before its real style arrives.
   *
   * ``load`` stays as a second trigger, in case a style ever reports loaded
   * before this listener is bound; whichever comes first wins, once.
   *
   * @param {() => Promise<void>} boot The boot handler.
   */
  const onFirstStyleLoad = (boot) => {
    let started = false;
    // Returns the boot's promise, so a caller that fires the event by hand
    // (the Vitest map stubs) can await the whole boot; MapLibre ignores it.
    const start = () => {
      if (started) return undefined;
      started = true;
      map.off('style.load', start);
      map.off('load', start);
      // SNOW-1624: tell the boot watchdog (map_boot_watchdog.js) the map
      // has started, which stands down its reload roundel.
      document.documentElement.dataset.mapStarted = '';
      return boot();
    };
    map.on('style.load', start);
    map.on('load', start);
  };

  onFirstStyleLoad(async () => {
    // SNOW-235: Fetch only the choropleth-critical payloads at boot.
    // L1/L2 overlay fetches have been removed from this Promise.all —
    // they are off by default and loaded lazily on first toggle via
    // ensureOverlayLoaded (see above); the resorts feed loads only when a
    // resort is saved or asked for (ensureResortsFeed, SNOW-1504). This trims ~123 KB
    // uncompressed from the critical path on every default-preference
    // first-load.
    //
    // SNOW-239: today-summaries replaced by a compact ratings fetch
    // (?d=<date>&country=ch, ~2 KB). Choropleth is painted via
    // setFeatureState — no more property-based rating on features.
    // SNOW-660: that date is the one the visitor ASKED for (``?d=``), and
    // nothing else. With an empty querystring the leg is skipped entirely
    // rather than fetched for a day the map picked itself: a request whose
    // only possible use is painting a day nobody chose is a request not
    // worth making, and skipping it also removes the late-landing frame that
    // SNOW-656 had to guard against.
    //
    // SNOW-638: these three fetches used to share this one Promise.all with
    // no guards on the regions/resorts legs, so a single always-rejecting
    // sibling took the whole boot handler down with it. /api/resorts.json
    // is deliberately NOT in sw.js's STATIC_PATHS (only the .geojson
    // sibling is) — offline, that fetch rejects on every single load,
    // which meant installRegionsLayers/applyCountryFilters/the choropleth
    // paint below never ran even though the regions feed itself was fine
    // and the sync dot (which only probes regions.geojson) showed green.
    // The three legs still run in parallel in ONE Promise.all — SNOW-235
    // trimmed this exact critical path, and serialising the regions fetch
    // ahead of ratings/resorts would silently reintroduce that cost. Each
    // leg now carries its own .catch() so a failing leg degrades on its
    // own instead of rejecting its siblings — the danger was never the
    // shared Promise.all, it was the unguarded legs; don't re-collapse
    // them into a single failure domain by dropping a .catch(), and don't
    // pull any leg out of this Promise.all to "fix" this again.
    // SNOW-660: the day the URL asked for — or, since SNOW-793, today when
    // it asked for none. Read once here so the fetch and the frame it is
    // unpacked from cannot disagree.
    //
    // This is the cold-load cost of the default: one single-date ratings
    // leg (~2 KB), already in this Promise.all and already parallel with
    // the regions fetch. The full-season payload stays lazy — the scrubber
    // does NOT reach for it to apply the default (see map_scrubber.js).
    const requestedDate = readDisplayDate();
    // SNOW-1529: the requested day's sub-levels, started with the legs below
    // but deliberately NOT one of them: the dots refine the colours, so a
    // slow or stalled sub-level feed must never hold up the regions or the
    // ratings. paintBootRatings applies it when it lands. Guarded like the
    // ratings leg — a failure resolves to {}, and the map draws flat colours.
    const bootSubdivisionsPromise = RATING_SUBDIVISIONS_URL && requestedDate
      ? fetch(RATING_SUBDIVISIONS_URL + '?d=' + requestedDate + '&country=ch').then(r => {
          if (!r.ok) throw new Error('rating subdivisions fetch failed');
          return r.json();
        }).catch(() => ({}))
      : Promise.resolve({});
    const [geojson, bootRatingsPayload, resorts] =
      await Promise.all([
        fetch(REGIONS_URL + '?country=ch').then(r => {
          if (!r.ok) throw new Error('regions fetch failed');
          return r.json();
        }).catch((err) => {
          console.warn('[map] regions fetch failed', err);
          return null;
        }),
        RATINGS_URL && requestedDate
          ? fetch(RATINGS_URL + '?d=' + requestedDate + '&country=ch').then(r => {
              if (!r.ok) throw new Error('ratings fetch failed');
              return r.json();
            }).catch(() => ({}))
          : Promise.resolve({}),
        // SNOW-638: guarded like the ratings leg above — RESORTS_BY_REGION
        // only feeds searchCore.buildEntry, which already falls back to []
        // for a region with no resorts data, so degrading here just means
        // search entries list no resorts while offline.
        fetch(RESORTS_URL).then(r => {
          if (!r.ok) throw new Error('resorts fetch failed');
          return r.json();
        }).catch(() => ({})),
      ]);
    if (!geojson || !Array.isArray(geojson.features)) {
      // No geometry to install — fail safe instead of leaving an uncaught
      // rejection. The sync dot probes this same URL, so a failure here
      // means it is not showing green either: the two agree, which is the
      // whole point of the ticket. A body with no feature list (a proxy's
      // error page parsed as JSON, a stub) is no geometry either.
      return;
    }
    Object.assign(RESORTS_BY_REGION, resorts);
    // bootRatingsPayload shape: { "YYYY-MM-DD": { region_id: rating_int } }.
    // SNOW-660: keyed by the REQUESTED day — with none asked for the payload
    // is the empty object the skipped leg resolved to, and this is empty too.
    const bootRatings = requestedDate ? (bootRatingsPayload[requestedDate] || {}) : {};

    // Assign a numeric id to every feature and build the lookup.
    // MapLibre's feature-state API requires numeric ids; regionID is a string
    // ("CH-4115") so we can't use it directly.
    geojson.features.forEach((f, i) => {
      f.id = i;
      // The API emits the region identifier as properties.id. Normalise to
      // properties.regionID so the rest of the code has a stable name.
      const regionID = f.properties.id;
      f.properties.regionID = regionID;
      // SNOW-239: no property-based rating; colour set via setFeatureState
      // below once the source is installed and the features are loadable.
      REGION_LOOKUP[i] = f.properties;
      FEATURE_BY_ID[i] = f;
      FEATURE_BY_REGION_ID[regionID] = f;
    });

    geojsonCache = geojson;
    // SNOW-478: derive the overlay label font from the just-loaded basemap
    // before installing any overlay symbol layer, so labels resolve against
    // this basemap's glyph server. Must run before the first install below.
    overlayTextFont = deriveOverlayTextFont();
    // SNOW-235: majorGeojsonCache / subGeojsonCache / resortsGeojsonCache
    // remain null until the user first enables that overlay tier; they are
    // populated by ensureOverlayLoaded below.
    // SNOW-978: before the regions, so the raster lands under the
    // choropleth. installTerrainFilterLayer also passes
    // `beforeId: 'regions-fill'` when that layer already exists, so the
    // ordering survives the styledata path running the two the other way
    // round.
    installTerrainFilterLayer();
    installRegionsLayers(geojson);
    // SNOW-979: after the regions — it sits above the choropleth. A reader
    // who has "Sync with map terrain" on gets the day now.
    installBulletinTerrainLayer();
    if (BULLETIN_TERRAIN_ELIGIBLE) syncBulletinTerrain();
    // The downloaded-areas overlay is a persisted preference now, so a
    // reload with it switched on has to arrive with the squares ON the map.
    // installRegionsLayers has just created the two layers VISIBLE (it reads
    // downloadedOverlayVisible for their layout), but visible layers over an
    // empty source paint nothing — only a refresh fills it. The other paths
    // that fill it are all reactions to something happening later (a basemap
    // swap, a lazy country load, a settling download, the switch itself), and
    // a boot where none of those fires is exactly the case being fixed. The
    // call is free when the overlay is off — refreshDownloadedOverlay returns
    // immediately — and self-retries on MapLibre idle if the style is not
    // settled enough to resolve a tile template yet.
    refreshDownloadedOverlay();
    // SNOW-235: installOverlayLayers / installResortsLayer are no longer
    // called here; they run inside ensureOverlayLoaded when each tier is
    // first requested. The styledata re-install handler below is
    // already null-safe (passes null caches ⇒ early-returns cleanly).

    // SNOW-172: CH geometry is now loaded; apply the initial filter.
    // SNOW-524: CH is deliberately NOT added to ``loadedCountries`` here any
    // more — that marked it loaded off the critical-path L4 + ratings fetches
    // alone, so its L1/L2 were never fetched and Switzerland could never reach
    // the same cached state as a country the user toggles on. The restore loop
    // below now runs the country load for CH too (skipping the two feeds this
    // block already fetched), and that call is what records it.
    applyCountryFilters();

    // SNOW-239: Paint today's choropleth via setFeatureState.
    // Gate on the 'data' event so setFeatureState calls stick —
    // if ratings resolved before the source finished loading, the calls
    // would silently no-op. The source emits 'data' with isSourceLoaded
    // once all features are available; we register a one-shot listener
    // that fires the paint loop and then removes itself.
    // SNOW-623: `clearMissing: false` — the boot frame covers the
    // initially-loaded country only, and a region with no geometry yet has
    // nothing to paint. Uses the local `map` rather than the module-scope
    // `MAP`, which this boot path runs before.
    // SNOW-660: renamed from ``paintTodayRatings``. It never painted "today"
    // as such, and now it paints only the day the URL asked for — so the old
    // name described the one behaviour this ticket removed.
    const paintBootRatings = () => {
      // No day is known at all — no ``?d=`` and no readable ``data-today``
      // — so there is nothing to paint and the choropleth stays uncoloured.
      // #map-date-ribbon says so on screen (map_season_ribbon.js), so the
      // blank map is a stated state rather than a page that looks broken.
      // Since SNOW-793 the ordinary cold boot does not reach this branch:
      // it has today.
      if (!requestedDate) return;
      // SNOW-656: do not paint this frame over a LATER commit. It lands
      // asynchronously — gated on the source's 'data' event — and the
      // scrubber may already have repainted for a day the visitor scrubbed
      // to. Because this paint runs with ``clearMissing: false``, it does
      // not wipe the map; it silently overwrites exactly those regions the
      // boot frame has a rating for, leaving them showing the wrong day's
      // colour beside correct neighbours, with nothing on screen to explain
      // the discrepancy.
      if (currentDisplayedDate && currentDisplayedDate !== requestedDate) return;
      self.pwaChoroplethCore.paintRatingsFrame(
        {
          featureById: FEATURE_BY_REGION_ID,
          intToRating: INT_TO_RATING,
          setRating: (featureId, rating) => {
            map.setFeatureState({ source: 'regions', id: featureId }, { rating });
            recordRegionRating(featureId, rating);
          },
        },
        bootRatings,
        { clearMissing: false },
      );
      // SNOW-1529: the same day's sub-levels, whenever they land. This runs
      // once the regions source is installed and loaded, so a response that
      // arrived first has been held by the promise until now. Behind the
      // same guard, checked again on arrival: a response for a day the
      // visitor has since left — committed, or painted by the scrubber or
      // the timelapse — is dropped.
      bootSubdivisionsPromise.then((payload) => {
        if (currentDisplayedDate && currentDisplayedDate !== requestedDate) return;
        if (SUBGRADE_DAY && SUBGRADE_DAY !== requestedDate) return;
        paintSubgrades(requestedDate, (payload || {})[requestedDate] || {});
      });
    };
    if (map.isSourceLoaded('regions')) {
      paintBootRatings();
    } else {
      const onSourceData = (e) => {
        if (e.sourceId === 'regions' && map.isSourceLoaded('regions')) {
          map.off('sourcedata', onSourceData);
          paintBootRatings();
        }
      };
      map.on('sourcedata', onSourceData);
    }

    // Load every enabled country — the ones restored from localStorage AND
    // Switzerland. SNOW-524: CH used to be excluded here, which is why it
    // alone never fetched its L1/L2 and could never reach the cached state
    // every other country reaches. It now takes the same path, minus the two
    // work the boot block above already did (L4 geometry, season ratings).
    // The L1/L2 fetches still run, landing in the offline cache off the
    // critical path so SNOW-235's trimmed first paint is preserved.
    //
    // SNOW-891: the UNION of the enabled providers' countries and the active
    // basemap's. The boundary outlines are now scoped to the basemap, and a
    // country whose geometry was never fetched draws no outline however the
    // filter reads — so opening on OpenFreeMap with SLF alone must still load
    // all four. Still un-awaited and still off the critical path, which stays
    // CH-L4 + ratings + resorts.
    const bootCountries = new Set(boundaryCountryCodes());
    for (const code of COUNTRY_KEYS) {
      if (countryState[code]) bootCountries.add(code);
    }
    //
    // SNOW-1186: their geometry reaches the sources in ONE write per source
    // rather than one per country. Each `setData` re-tiles the whole merged
    // collection and repaints, so FR, AT and IT landing a second apart meant
    // three re-tiles of a growing set and a repaint after each. The hold is
    // released when every boot country's geometry has merged (or its load
    // has failed), and capped so one slow country cannot keep the others
    // off the map: past the cap, whatever has landed is drawn and later
    // arrivals write straight through as before.
    sourceBatch.hold();
    // Inside a country load a throwing setData was caught by its catch and
    // logged; the deferred flush runs outside it, so it is caught here.
    const releaseHold = () => {
      try {
        sourceBatch.release();
      } catch (err) {
        console.warn('[map] Failed to apply boot country geometry', err);
      }
    };
    const holdCap = setTimeout(releaseHold, BOOT_GEOMETRY_HOLD_MS);
    Promise.all([...bootCountries].map((code) => new Promise((resolve) => {
      // SNOW-957: a country only the basemap outlines skips its season
      // ratings, which back a fill that never paints for it.
      ensureCountryLoaded(code, {
        isBootCountry: code === 'ch',
        onGeometryMerged: resolve,
        boundaryOnly: !countryState[code],
      })
        .catch(() => {})
        .finally(resolve);
    }))).then(() => {
      clearTimeout(holdCap);
      releaseHold();
    });

    // SNOW-235: Restore any overlay tiers the user had enabled in a prior
    // session. These fire after the choropleth installs (not awaited) so
    // they never block first paint. There will be a brief window where the
    // choropleth is visible but the overlay is still fetching — this is
    // intentional and an improvement over the previous blocking behaviour.
    // SNOW-518: a boot restore silently warms the same cache a toggle would,
    // so it must green the dashboard dot the same way the toggle handler
    // does at ``snowdesk:overlay-load`` above — otherwise the dot reads grey
    // until the next popover open even though the feed is already available
    // offline. ``overlayLoaded[key]`` is only true after a successful load
    // (the offline-toast paths in ``_loadOverlay`` early-return leaving it
    // false), so this never over-claims; markCached itself no-ops for keys
    // it doesn't recognise. If the user toggles the same tier on mid-restore,
    // ``ensureOverlayLoaded`` hands both callers the one in-flight promise, so
    // markCached can fire twice for a single load — harmless, as it just
    // repaints the dot to the same "cached" state.
    const restoreOverlay = (key) =>
      ensureOverlayLoaded(key)
        .then(() => {
          if (overlayLoaded[key]) window.pwaLayerSyncStatus?.markCached(key);
        })
        .catch(() => {});

    for (const key of ['l1', 'l2']) {
      if (overlayState[key]) restoreOverlay(key);
    }

    // The bulletin boundary rides along with the Bulletins row rather than
    // having a toggle of its own (SNOW-656 moved it off L4 — see
    // OVERLAY_VISIBILITY_GOVERNOR), so it loads at boot whenever that row is
    // on, which is the default. Its data is per-date and network-only, so
    // this is a real fetch on every boot, not a cache read — it degrades
    // silently when it fails (see the l3 branch of _loadOverlay). No
    // suppression can be active this early: the downloads overlay starts off
    // and edit mode suppresses from a MAP_READY_PROMISE callback.
    if (overlayState.bulletins) restoreOverlay('l3');

    // SNOW-414: favourites is default-ON (unlike the tiers above), so an
    // eligible user's saved pins load at boot rather than waiting for a
    // toggle. Anonymous/ineligible visitors never reach this branch —
    // ensureOverlayLoaded('favourites') also short-circuits on
    // !FAVOURITES_ELIGIBLE as a second guard.
    if (FAVOURITES_ELIGIBLE && overlayState.favourites) {
      restoreOverlay('favourites');
    } else if (FAVOURITES_ELIGIBLE) {
      // SNOW-1504: a saved resort is drawn with no switch, so its dot needs
      // the feed even with the favourites overlay off. Reading it loads the
      // resorts feed when there is one (syncFavouritedResortIds).
      loadFavouritesFeed();
    }

    // SNOW-419: restore the community-reports overlay. On by default since
    // SNOW-1290, so this fires for everyone who has not switched it off.
    if (COMMUNITY_REPORTS_ELIGIBLE && overlayState.community_reports) {
      restoreOverlay('community_reports');
    }

    // SNOW-761: restore the weather overlay if the user had it enabled in a
    // prior session. Off by default, so this only fires for a returning
    // user who opted in.
    if (overlayState.weather) {
      restoreOverlay('weather');
    }

    // SNOW-687: restore the routes overlay. On by default since SNOW-1731
    // (every line on one map), so this fires for every eligible reader who
    // has not switched it off.
    if (ROUTES_ELIGIBLE && overlayState.routes) {
      restoreOverlay('routes');
    }

    // SNOW-1742: Your season, ticked by default, loads whether or not
    // Routes is on. Held off the map (not unloaded) with Conditions off.
    if (TRIP_LINES_URL && overlayState.your_season) {
      restoreOverlay('your_season');
    }

    // Interaction
    let selectedId = null;

    // SNOW-318: Popup state — decoupled from the selection state. No gesture
    // opens the region popup any more (selecting a region only moves the
    // highlight/ribbon/readout/hash), so this state is dormant unless the
    // popup is opened programmatically; the decoupling below still holds.

    // ---- URL fragment state (SNOW-39) ----
    //
    // The currently-selected region is mirrored in ``location.hash`` as
    // ``#CH-xxxx`` so the back button drops the selection (instead of
    // leaving the page) and so a deep link restores it on load.
    //
    // ``popupHistoryOpen`` tracks whether our hash is currently the top
    // history entry — drives push-vs-replace on the next open.
    //
    // ``popupHashWasPushed`` tracks whether the current history entry is
    // one *we* pushed via ``pushState``, as opposed to the entry the user
    // landed on (e.g. arriving at ``/map/#CH-4115`` from the bulletin
    // page). Only pushed entries are safe to dismiss via ``history.back()``
    // — popping a landed-on entry navigates the user off the map and
    // straight back to wherever they came from, which is the trap this
    // flag guards against. When false, ``clearTooltip`` clears the hash
    // via ``replaceState`` instead.
    //
    // ``popstateInProgress`` blocks the recursive ``clearTooltip ->
    // history.back -> popstate -> clearTooltip`` path during back-button
    // dismissal.
    let popupHistoryOpen = false;
    let popupHashWasPushed = false;
    let popstateInProgress = false;

    // `featureBBox` was declared here until SNOW-811, which needed the same
    // computation from `window.pwaMapFocus.region()` — outside this block.
    // It moved to module scope rather than being copied; the name resolves
    // to the one definition and every call site below is unchanged.

    // Fit the viewport to a region's bounds. Shared between the double-click
    // gesture and the panel rows' focus press so both use the same padding,
    // maxZoom, and duration — the extra top padding leaves room for the
    // popup body above.
    //
    // THE CAP IS CORRECT HERE and is the only place it still is: this
    // frames a micro-region, which is tens of kilometres across. SNOW-972
    // removed it from the two paths that frame a ROUTE, where it was
    // borrowed from this one on the reasoning that the two "frame alike".
    const zoomToFeatureBounds = (feature) => {
      map.fitBounds(featureBBox(feature), {
        padding: { top: 60, right: 40, bottom: 40, left: 40 },
        maxZoom: REGION_FIT_MAX_ZOOM,
        duration: 400,
      });
    };

    // SNOW-895: `openRegionPopup` and its whole state machine lived here —
    // the popup a region tap used to open, its two teardown helpers
    // (`closePopupOnly` / `dismissActivePopupSilently`), the `summarySeq`
    // race guard, and `featureNorthAnchor`, which had no other caller.
    //
    // The trigger was removed long ago, because the popup covered the terrain
    // the visitor had just tapped, and the code was kept "pending a decision
    // on a replacement detail surface" that no ticket ever owned. The
    // 2026-09-10 map review found what that cost: `activePopup` was assigned
    // in exactly one place, inside the unreachable function, so the nine live
    // calls into the teardown helpers scattered through selection, search and
    // the timelapse were all permanent no-ops — code that read as careful
    // sequencing and did nothing whatsoever.
    //
    // `api:region_summary` outlived the popup as the chip panel's source
    // until SNOW-1173 retired that panel; the region sheet's body
    // (`public:region_sheet_partial`) is what the map reads now.

    // SNOW-973: the surface that describes ONE thing on the map — the
    // place sheet (a resort pin, a favourite pin, the reader's location),
    // on every width since SNOW-1519, which retired the anchored popup a
    // desktop click on a favourite opened. It sat beside the route detail
    // sheet here until SNOW-1095 removed the sheet. It is
    // dismissed by the gestures that move the reader on from what they
    // were looking at: deselecting a region, tapping a different one,
    // entering pin-placement focus.
    //
    // Deliberately NOT `pwaMapOverlays.closeAll()`, which would take the
    // layers menu and the three UGC panels with it. Two of the three
    // callers below are MAP TAPS, and map_sheet.js suppresses click-outside
    // for `#map` on purpose — a panel is not dismissed by working the map
    // underneath it, and routing these through the registry would reverse
    // that decision for every sheet as a side effect of this ticket.
    const closeMapDetailSurfaces = () => {
      // SNOW-1100: the resort/pin detail is the place sheet, which MapSheet
      // never closes on a tap inside #map — so it is closed here.
      window.pwaPlaceSheet?.close();
    };

    // SNOW-499 / SNOW-1161: a tapped resort opens the place sheet, on every
    // width — at PEEK on a phone, as the inset panel on a desktop. The
    // resort popup that answered a desktop click until SNOW-1161 described
    // the resort a third way (no danger, no weather, its own Save control);
    // docs/decisions/the-map-opens-a-resort-in-the-sheet.md.
    // `lngLat` is the pin, for the sheet's leader line (sheet_leader.js).
    //
    // SNOW-1504: the resort becomes the one asked for, and its dot is drawn
    // BEFORE the sheet opens — the sheet's own snowdesk:place-sheet-changed
    // then names this resort, so the dot stays until the sheet moves on.
    const openResortSheet = (resortId, name, lngLat) => {
      if (resortId == null) return false;
      const previous = selectedResortSlug;
      selectedResortSlug = String(resortId);
      applyResortPinFilter();
      if (!window.pwaPlaceSheet?.open({
        kind: 'resort', id: String(resortId), name: name || '', lngLat: lngLat || null,
      })) {
        selectedResortSlug = previous;
        applyResortPinFilter();
        return false;
      }
      return true;
    };
    const openResortFeature = (resortFeature) =>
      openResortSheet(
        resortFeature.properties && resortFeature.properties.id,
        resortFeature.properties && resortFeature.properties.name,
        resortFeature.geometry && resortFeature.geometry.coordinates
          ? resortFeature.geometry.coordinates.slice(0, 2)
          : null,
      );

    /**
     * Take the reader to one resort: fly to its pin and open its sheet.
     *
     * SNOW-1161 — every way into a resort from INSIDE the map lands here
     * (the resort page's "See on the map", a search pick, the region
     * sheet's "Resorts in this region"), so a resort reached any way
     * looks the same as a resort tapped. Zooms in only, as
     * ``pwaMapFocus.point`` does. A slug or name matching nothing in the
     * loaded feed is silent and returns false, so the caller can fall back.
     *
     * @param {(props: Object) => boolean} matches Picks the resort's
     *   feature by its properties.
     * @param {boolean} [keepZoom] Another panel asked for it: keep the
     *   zoom and pan only if the pin is out of view (``panIntoView``).
     * @returns {boolean} Whether a resort was found and opened.
     */
    const focusResort = (matches, keepZoom = false) => {
      const features = resortsGeojsonCache && resortsGeojsonCache.features;
      if (!Array.isArray(features)) return false;
      const feature = features.find((f) => f && f.properties && matches(f.properties));
      if (!feature) return false;
      if (!keepZoom) {
        map.flyTo({
          center: feature.geometry.coordinates,
          zoom: Math.max(map.getZoom(), POINT_FOCUS_ZOOM),
        });
      }
      openResortFeature(feature);
      // After the open: the panel the pin must clear is the one that just
      // opened, and it has no box to measure until it shows.
      if (keepZoom) panIntoView(feature.geometry.coordinates, 'place-sheet');
      return true;
    };

    /**
     * Pan a point into the part of the map no panel covers, at the zoom
     * the reader chose — and leave the camera alone when it is already
     * there.
     *
     * Moving between the map's panels (a region's resort, the back pill)
     * is not a request to look closer (Hugo, 25 Oct 2026): the camera
     * stays put unless the place would be off screen or under a panel.
     * Two things cover the map, and neither describes the other: the
     * camera padding is a phone sheet's footprint (map_sheet.js writes it
     * on phones only), while a desktop sheet docks in the left column and
     * is in no padding at all — so the open panel's own box is measured
     * too, and a pan clears it by centring the point in what is left.
     *
     * @param {[number, number]} lngLat The point.
     * @param {string} panelId The panel that has just opened for it.
     * @returns {void}
     */
    const panIntoView = (lngLat, panelId) => {
      const canvas = map.getCanvas();
      const frame = canvas.getBoundingClientRect();
      const point = map.project(lngLat);
      const pad = map.getPadding() || {};
      const panel = document.getElementById(panelId);
      const box = panel && !panel.hidden ? panel.getBoundingClientRect() : null;
      // A panel docked in the left column, beside the map rather than
      // across its foot (a phone sheet spans the width): the column's
      // width is covered at every height, since the panel opens at its
      // peek and grows down the column as its body arrives.
      const leftCover = box && box.width > 0 && box.width < frame.width / 2
        && box.left < frame.left + frame.width / 2
        ? Math.max(0, box.right - frame.left)
        : 0;
      const visible = point.x >= Math.max(pad.left || 0, leftCover)
        && point.x <= canvas.clientWidth - (pad.right || 0)
        && point.y >= (pad.top || 0)
        && point.y <= canvas.clientHeight - (pad.bottom || 0);
      if (visible) return;
      // ``offset`` rather than ``padding``: an easeTo padding stays on the
      // camera afterwards, and map_sheet.js is its one writer.
      map.easeTo({ center: lngLat, offset: [leftCover / 2, 0] });
    };

    /**
     * ``focusResort`` once the resorts feed is on the map.
     *
     * The feed is read only when something needs it (ensureResortsFeed,
     * SNOW-1504): the resort is opened once it has landed, and its one pin
     * is drawn as the sheet opens (openResortSheet). Nothing is switched
     * on and nothing is stored: no other resort appears.
     *
     * @param {(props: Object) => boolean} matches As ``focusResort``.
     * @param {() => void} [onMissing] Called when the loaded feed has no
     *   such resort.
     * @param {boolean} [keepZoom] As ``focusResort``.
     * @returns {void}
     */
    const openResort = (matches, onMissing, keepZoom = false) => {
      if (focusResort(matches, keepZoom)) return;
      if (resortsGeojsonCache) {
        onMissing?.();
        return;
      }
      ensureResortsFeed().then(() => {
        if (!focusResort(matches, keepZoom)) onMissing?.();
      });
    };

    // SNOW-1161: the region sheet's "Resorts in this region" asks for a
    // resort by slug (map_region_sheet.js) instead of leaving the map. A
    // resort with no pin is not in the feed, but its sheet needs none — the
    // body is the resort page's own, read by slug — so it opens in the
    // panel all the same, with no pin to fly to and no leader line (Hugo,
    // 27 Oct 2026: Val d'Entremont left the map while Champex beside it
    // did not). Only a map that cannot open the sheet goes to the page.
    document.addEventListener('snowdesk:resort-open', (ev) => {
      const slug = ev.detail && ev.detail.slug;
      const href = ev.detail && ev.detail.href;
      if (!slug) return;
      // Asked for from another panel, so the camera keeps its zoom.
      openResort((props) => props.id === slug, () => {
        if (!openResortSheet(slug, '', null) && href) window.location.assign(href);
      }, true);
    });


    // A map panel's region row (a resort's region, a weather point's) asks
    // for a region by id (map_panel_trail.js, Hugo, 25 Oct 2026). It is
    // chosen as a search pick chooses one: the selection moves, the sheet
    // opens (or opens again for the region already selected) and the map
    // frames it. A region the map does not draw goes to its page.
    document.addEventListener('snowdesk:region-open', (ev) => {
      const regionID = ev.detail && ev.detail.region_id;
      const href = ev.detail && ev.detail.href;
      if (!regionID) return;
      openRegion(regionID, {
        onMissing: () => { if (href) window.location.assign(href); },
      });
    });

    // SNOW-1625: a region asked for by id — a region row, a Today card, a
    // /map/#<region> link — is selected and framed once the map has it.
    // Only Switzerland's regions are drawn by the time the page's own boot
    // reads the hash; France's, Austria's and Italy's arrive a moment later,
    // one fetch per country. A region in one of those is held until its
    // country's regions land (`snowdesk:regions-loaded`), rather than
    // dropped as unknown: "Open Méribel on the map" did nothing at all.
    //
    // Its country's ratings are asked for as well, when no provider row
    // claims the country, so a held `?d=` (map_scrubber.js, SNOW-927) can
    // reach the day the link names: France's ratings alone carry
    // tomorrow's bulletin on an evening before SLF's arrives. A country no
    // row claims is never filled (applyCountryFilters), so this changes the
    // day, not the colours.
    //
    // One region is held at a time; a later ask replaces it, and any
    // selection or dismissal meanwhile (a tap, a search pick, a close, a
    // back) drops it: the reader's own choice wins.
    let heldRegion = null;
    const countryOfRegion = (regionID) => {
      const code = String(regionID).slice(0, 2).toLowerCase();
      return COUNTRY_KEYS.includes(code) ? code : null;
    };
    const showRegion = (feature, urlMode) => {
      if (feature.id === selectedId) window.pwaRegionSheet?.reopen?.();
      selectFeature(feature.id, { urlMode });
      window.pwaMapFocus?.region?.(feature.properties.regionID);
    };
    /**
     * Select and frame a region by id, now or once its country has loaded.
     *
     * @param {string} regionID An EAWS micro-region id ("FR-10").
     * @param {{urlMode?: string, onMissing?: function(): void}} [options]
     *   ``urlMode`` as ``selectFeature``'s; ``onMissing`` runs when no
     *   country the map loads can carry the region.
     * @returns {void}
     */
    const openRegion = (regionID, { urlMode = 'push', onMissing = null } = {}) => {
      heldRegion = null;
      const feature = FEATURE_BY_REGION_ID[regionID];
      if (feature) {
        showRegion(feature, urlMode);
        return;
      }
      const code = countryOfRegion(regionID);
      if (!code || loadedCountries.has(code)) {
        onMissing?.();
        return;
      }
      heldRegion = { regionID, urlMode };
      ensureCountryLoaded(code, { boundaryOnly: !countryState[code] }).catch(() => {});
      if (!countryState[code]) loadCountryRatings(code).catch(() => {});
    };
    document.addEventListener('snowdesk:regions-loaded', (ev) => {
      if (!heldRegion) return;
      const ids = (ev.detail && ev.detail.regionIDs) || [];
      if (!ids.includes(heldRegion.regionID)) return;
      const held = heldRegion;
      heldRegion = null;
      const feature = FEATURE_BY_REGION_ID[held.regionID];
      if (feature) showRegion(feature, held.urlMode);
    });
    // Every selection and every dismissal announces itself here, so this
    // is where a hold is dropped. A held region's own selection runs after
    // the hold is already spent, so it never cancels itself.
    document.addEventListener('snowdesk:region-selected', () => { heldRegion = null; });

    // Pin-positioning focus (static/js/map_placement_focus.js) clears every
    // app layer off the basemap while the user places a favourite, an
    // observation, or a resort. The popups are the other things floating over
    // the map, and one anchored to a region that is no longer drawn is a
    // leftover rather than context — dismiss both on entry. Nothing reopens
    // them on exit: by then the user has usually panned the map, so the old
    // anchor no longer points at anything they are looking at. The region
    // *selection* is untouched (its highlight is a layer, so it comes back
    // with the rest), which is why this closes the popup rather than calling
    // clearTooltip.
    document.addEventListener('snowdesk:placement-focus', (e) => {
      if (!(e.detail && e.detail.active)) return;
      closeMapDetailSurfaces();
    });

    // Clear the selection state for the currently-focused region (deselects
    // the map highlight) and keep the URL hash in sync. Called on genuine
    // empty-map-canvas taps and on back-button navigation.
    const clearSelectionDom = () => {
      // SNOW-1625: a back past the selection is a dismissal too.
      heldRegion = null;
      if (selectedId !== null) {
        setRegionEmphasis(map, selectedId, { selected: false });
        // triggerRepaint ensures the regions-line-selected layer (which reads
        // feature-state via paint line-opacity) redraws immediately.
        map.triggerRepaint();
        selectedId = null;
      }
    };

    // User-facing dismiss path. Clears the selection and keeps the URL hash
    // in sync with the history stack:
    //
    //   - When we pushed the current history entry, pop it via
    //     history.back(). The popstate handler then calls clearSelectionDom.
    //   - When the current entry is the one the user landed on, replace
    //     the hash via replaceState and clear selection directly.
    const clearTooltip = () => {
      if (popstateInProgress) {
        clearSelectionDom();
        return;
      }
      if (popupHashWasPushed) {
        history.back();
        return;
      }
      if (popupHistoryOpen) {
        const cleanUrl = location.pathname + location.search;
        history.replaceState(null, '', cleanUrl);
        popupHistoryOpen = false;
      }
      clearSelectionDom();
    };

    // Push or replace the URL hash to point at ``regionID``. First open
    // of a session pushes a single entry; subsequent region taps replace
    // it so the back stack grows by exactly one no matter how many
    // regions the user sweeps through. ``popupHashWasPushed`` only
    // flips on the pushState branch — replaceState doesn't change the
    // pushed-ness of the underlying entry, so an initial-load hash that
    // gets retargeted via replaceState still isn't safe to ``history.back``.
    //
    // SNOW-1744: the address is built by pwaMapAddressCore, so a region
    // replaces a resort or weather point the address named (?resort=,
    // ?weather=) rather than sitting beside it.
    const syncUrlForRegion = (regionID) => {
      const url = addressFor({ kind: 'region', id: regionID });
      const state = { popup: regionID };
      if (!popupHistoryOpen) {
        // SNOW-1744: a region replaces an open resort or weather point, so
        // the entry Back returns to must not name the point either — Back
        // there reopens nothing, and a reload would resurrect it. The
        // point is dropped from the current entry before the push.
        replaceAddress(null);
        history.pushState(state, '', url);
        popupHistoryOpen = true;
        popupHashWasPushed = true;
      } else {
        history.replaceState(state, '', url);
      }
    };

    /**
     * The address naming ``selection`` (SNOW-1744), the rest kept.
     *
     * @param {?{kind: string, id: string}} selection What is open, or null.
     * @returns {string} Path, query and hash.
     */
    const addressFor = (selection) => {
      const core = window.pwaMapAddressCore;
      if (core) return core.addressFor(location, selection);
      // Without the core, the pre-SNOW-1744 behaviour: a region is its
      // hash and nothing else is written.
      const base = location.pathname + location.search;
      return selection && selection.kind === 'region' ? base + '#' + selection.id : base + location.hash;
    };

    /**
     * Replace the address with the one naming ``selection``, adding no
     * history step, and only when it differs.
     *
     * @param {?{kind: string, id: string}} selection What is open, or null.
     * @returns {void}
     */
    const replaceAddress = (selection) => {
      const next = addressFor(selection);
      if (next !== location.pathname + location.search + location.hash) {
        history.replaceState(null, '', next);
      }
    };

    /**
     * A resort or weather point has opened: it becomes the one thing the
     * map has selected, and the address names it (SNOW-1744).
     *
     * The selected region is dropped the way a back past it drops it —
     * highlight off, and a null ``snowdesk:region-selected`` so the search
     * pill's readout, the ribbon and the region sheet let it go — but not
     * through ``deselectRegion``, which would close the sheet that has just
     * opened. The entry is replaced rather than popped, so neither history
     * flag may still claim a region hash: a later dismissal must not
     * ``history.back()`` over it.
     *
     * @param {{kind: string, id: string}} selection The resort or point.
     * @returns {void}
     */
    const showPointInAddress = (selection) => {
      if (selectedId !== null) {
        clearSelectionDom();
        document.dispatchEvent(new CustomEvent('snowdesk:region-selected', {
          detail: { region_id: null, region_name: null },
        }));
      }
      popupHistoryOpen = false;
      popupHashWasPushed = false;
      replaceAddress(selection);
    };

    /**
     * A sheet that named a point has closed or moved on: take its own
     * parameter out of the address and leave the rest alone. The rest
     * matters: one object sheet opening closes the other, and the two
     * events can come in either order, so a weather sheet's close must
     * not take the resort that replaced it out with it.
     *
     * @param {string} param The query key the closed sheet owned.
     * @returns {void}
     */
    const dropPointFromAddress = (param) => {
      const params = new URLSearchParams(location.search);
      if (!params.has(param)) return;
      params.delete(param);
      const query = params.toString();
      history.replaceState(
        history.state,
        '',
        location.pathname + (query ? `?${query}` : '') + location.hash,
      );
    };

    document.addEventListener('snowdesk:place-sheet-changed', (ev) => {
      const detail = /** @type {CustomEvent} */ (ev).detail;
      if (detail && detail.kind === 'resort' && detail.id) {
        showPointInAddress({ kind: 'resort', id: String(detail.id) });
        return;
      }
      dropPointFromAddress('resort');
    });
    document.addEventListener('snowdesk:weather-sheet-changed', (ev) => {
      const detail = /** @type {CustomEvent} */ (ev).detail;
      if (detail && detail.shortId) {
        showPointInAddress({ kind: 'weather', id: String(detail.shortId) });
        return;
      }
      dropPointFromAddress('weather');
    });

    // Deselect the currently-focused region: drop the highlight, clear the URL
    // hash, and tell the ribbon/readout there is no region. Shared by the
    // empty-canvas tap and the re-tap-to-deselect gesture so both produce
    // exactly the same end state.
    const deselectRegion = () => {
      closeMapDetailSurfaces();
      clearTooltip();
      document.dispatchEvent(new CustomEvent('snowdesk:region-selected', {
        detail: { region_id: null, region_name: null },
      }));
    };

    // The Conditions switch changes the map, not the sheets (Hugo, 30 Nov
    // 2026: "the toggle is the map, not the data"). A region is tapped,
    // searched, linked and kept selected the same way with Conditions on
    // or off, and its sheet reads the map's day either way. SNOW-1422's
    // Terrain rules (no region taps, a switch to Conditions on today
    // before any other way in, entering Terrain dropping the selection)
    // are gone.

    // Re-usable selection logic. Both the map click handler and the search
    // dropdown route through this so "make this region the active one" has
    // a single definition.
    //
    // Selecting a region no longer opens the region popup — it only moves the
    // selection (highlight + ribbon + readout + hash). Re-tapping the selected
    // region deselects it, but that toggle lives in the map click handler
    // rather than here: popstate/hashchange/initial-load all call selectFeature
    // with the id that may already be selected, and those must be no-ops.
    //
    // ``urlMode`` controls how the URL hash is reconciled after the popup opens:
    //   'push' (default, user-initiated) — writes the hash via push/replaceState.
    //   'mark' — skips the write because the URL already matches (popstate,
    //   hashchange, initial load) and just records that our hash is the active
    //   history entry.
    //
    // ``via`` (SNOW-1098) rides out on the event so a listener can tell a
    // map TAP from the other routes into a selection. The region sheet
    // opens for every route since 16 Oct, and on every width since
    // SNOW-1173, so it no longer branches on it.
    const selectFeature = async (
      numericId,
      { urlMode = 'push', via = '' } = {},
    ) => {
      // Already the active region — nothing to change. The deselect toggle is
      // the click handler's job (see deselectRegion), so that a repeated
      // popstate/hashchange for the same hash can't drop the selection.
      if (numericId === selectedId) return;

      // Switching to a different region: drop the old highlight first.
      if (selectedId !== null) {
        setRegionEmphasis(map, selectedId, { selected: false });
      }

      selectedId = numericId;
      setRegionEmphasis(map, selectedId, { selected: true });
      // SNOW-174: trigger an immediate repaint so the regions-line-selected
      // layer (paint line-opacity reads feature-state) activates on this frame.
      map.triggerRepaint();

      const props = REGION_LOOKUP[numericId];

      // Keep the URL hash in sync so the selected region stays deep-linkable
      // regardless of whether the popup fetch succeeds.
      if (urlMode === 'push') {
        syncUrlForRegion(props.regionID);
      } else if (urlMode === 'mark') {
        popupHistoryOpen = true;
      }

      // Announce the selection to the season ribbon + readout. Include the
      // display name and slug so the readout can label the region and build its
      // bulletin link without a second lookup.
      document.dispatchEvent(new CustomEvent('snowdesk:region-selected', {
        detail: {
          region_id: props.regionID,
          region_name: props.name || props.regionID,
          region_slug: props.slug || '',
          // SNOW-314 prototype: L2 (sub) + L1 (major) names so the season-header
          // readout can build a breadcrumb mirroring the visible map overlays.
          subregion_name: props.subregion_name || '',
          major_name: props.major_name || '',
          via,
        },
      }));
    };

    // SNOW-1118: the tour's "Tap a region" step shows a real region rather
    // than describing one. map_help.js asks for it, and this answers: the
    // region already selected (its sheet opened again), or else the one
    // under the middle of the map, or failing that any region in view. The
    // selection opens the region sheet on every width, as any selection
    // does (map_region_sheet.js, SNOW-1173), and that sheet is what the
    // step points at.
    //
    // Leaving the step releases it: a selection the tour made is dropped,
    // so the visitor ends the tour on the map they started it on. One they
    // made themselves is theirs, and stays.
    let tourSelectedId = null;
    document.addEventListener('snowdesk:map-help-show-region', () => {
      if (selectedId !== null) {
        window.pwaRegionSheet?.reopen?.();
        return;
      }
      if (!map.getLayer('regions-fill')) return;
      const canvas = map.getCanvas();
      const middle = [canvas.clientWidth / 2, canvas.clientHeight / 2];
      const hit =
        map.queryRenderedFeatures(middle, { layers: ['regions-fill'] })[0] ||
        map.queryRenderedFeatures({ layers: ['regions-fill'] })[0];
      if (!hit || hit.id === undefined || !REGION_LOOKUP[hit.id]) return;
      tourSelectedId = hit.id;
      selectFeature(hit.id, { via: 'tour' });
    });
    document.addEventListener('snowdesk:map-help-release-region', () => {
      if (tourSelectedId !== null && selectedId === tourSelectedId) deselectRegion();
      tourSelectedId = null;
    });

    // SNOW-445: favourite / community-observation / report-cluster markers sit
    // ON TOP of the region choropleth. MapLibre has no stopPropagation between
    // layer-scoped click handlers, so without a carve-out a tap on a marker
    // would BOTH activate the marker AND select the region under it — a jarring
    // double-action. These markers therefore own their tap: a click on a marker
    // glyph activates the marker and never selects the region beneath it.
    //
    // The hotspot is the glyph's own rendered hit-area. markerUnderPoint()
    // point-tests it, and the desktop pointer asks the same function
    // (resolveMapTap, SNOW-1585), so the exclusion zone lines up precisely
    // with the pointer affordance: no
    // padding, and it honours each icon's anchor/offset (e.g. the flag glyph
    // anchored bottom-left) rather than a symmetric box around the cursor.
    //
    // Resort pins are deliberately NOT in this set — a resort pin is a proxy
    // for its parent region, so tapping one is meant to select that region.
    //
    // The layer order below is the priority order: it breaks ties when two
    // marker glyphs overlap under the tap (cluster > favourite > report).
    //
    // SNOW-687: 'routes-line' joins the set LAST, and last means lowest
    // priority. A route is a long thin thing that runs UNDER other markers
    // for most of its length, so a favourite star or a report pin sitting
    // on top of one still wins the tap; the route only claims taps nothing
    // else wanted. It is still in the set rather than out of it, because a
    // tap on a track has to open that track rather than select the region
    // the track happens to cross. The casing is deliberately absent: the
    // line's tap tolerance is set explicitly by ROUTE_TAP_SLOP_PX below,
    // and querying a second, wider layer as well would make that tolerance
    // whatever the casing's width happened to be.
    //
    // SNOW-1218 took out SNOW-764's 'routes-line-pending': a pending
    // share is drawn by these same layers now.
    //
    // SNOW-1017: and the two leg layers, alongside 'routes-line' rather
    // than instead of it (SNOW-910's slope layers held this place before
    // them). They are not an addition to what is tappable — they are where
    // a legged route now draws, and 'routes-line' no longer draws it, so
    // leaving them out would make every such route untappable and send
    // the tap through to the region underneath. Their features carry the
    // route's uuid for exactly this (see route_legs_core.js). The two
    // slope layers are here on the same terms: from z14 they are where a
    // sampled route draws, and their segments carry the uuid too.
    //
    // The transition markers are absent on
    // the endpoint markers' reasoning: each sits on a leg's own first
    // coordinate, well inside the 8px tolerance below.
    //
    const MARKER_EXCLUSION_LAYERS = [
      'community-reports-clusters',
      'favourites-pin',
      'community-reports-point',
      'routes-leg-climb',
      'routes-leg-descent',
      'routes-slope-line',
      'routes-slope-unknown',
      // A ride is the route's only line between its stations.
      'routes-lift',
      // SNOW-1731: every trip's line at rest, drawn over the routes' flat
      // line, so ahead of it here.
      ...TRIP_LINES_TAP_LAYERS,
      'routes-line',
      // SNOW-1213: the trip an arrival drew, under the routes: a saved
      // route over it is the one with actions.
      ...TRIP_ROUTE_TAP_LAYERS,
      // SNOW-1278: the SAC tour open in the panel.
      ...TOUR_ROUTE_TAP_LAYERS,
    ];

    // The route line's tap tolerance, in pixels either side of the touch.
    //
    // A pin is a glyph roughly 18px across, so an exact-point hit test lands
    // on it and "the tappable area matches what the user sees" is a true
    // description. A route line is 1.5px wide at z6 and 4px at z12 (see
    // installRoutesLayer's line-width interpolation), and an exact-point
    // test against a 1.5px line is a target no finger can hit — so the tap
    // fell through to regions-fill and SELECTED THE REGION instead, which
    // is what the route tap did in practice for its whole life.
    //
    // 8px is about a third of a fingertip and well inside the gap between
    // two markers, so it makes the line reachable without letting it
    // reach across to steal taps that were aimed at something else.
    const ROUTE_TAP_SLOP_PX = 8;

    /** The exclusion layers that are lines rather than points (SNOW-764). */
    const ROUTE_LINE_LAYERS = [
      ...TRIP_LINES_TAP_LAYERS,
      'routes-line',
      'routes-leg-climb',
      'routes-leg-descent',
      'routes-slope-line',
      'routes-slope-unknown',
      'routes-lift',
      ...TRIP_ROUTE_TAP_LAYERS,
      ...TOUR_ROUTE_TAP_LAYERS,
    ];

    /**
     * Whether a line feature is the line whose panel is open: the line
     * markerUnderPoint's pick keeps (SNOW-1735).
     *
     * Read from the panel's bound identity, not its cursor, so a line with
     * no height profile — whose panel has no cursor — is still the open
     * one.
     *
     * A pending share is matched by its token: it has no uuid. A trip's
     * line carries neither, and is matched by the layer it is drawn in
     * (SNOW-1213); the open tour the same way (SNOW-1278).
     *
     * @param {object} feature A tapped line feature.
     * @returns {boolean}
     */
    const isSelectedLine = (feature) => {
      const identity = boundRouteIdentity;
      if (!feature || !identity || !window.pwaRouteRail?.isOpen?.()) return false;
      const props = feature.properties || {};
      const layerId = feature.layer && feature.layer.id;
      if (identity.trip === true) return TRIP_ROUTE_TAP_LAYERS.includes(layerId);
      if (identity.tour === true) return TOUR_ROUTE_TAP_LAYERS.includes(layerId);
      if (identity.uuid) return props.uuid === identity.uuid;
      return !!identity.token && props.token === identity.token;
    };

    /**
     * Whether a line feature is the open line and its panel is following
     * it: the test tapOpenRoute places the point by.
     *
     * @param {object} feature A tapped line feature.
     * @returns {boolean}
     */
    const isOpenLine = (feature) => routeCursorLive() && isSelectedLine(feature);

    // Return the highest-priority marker whose rendered glyph is under the tap
    // point, or null. Filters to layers actually present because these
    // overlays are lazy-installed and queryRenderedFeatures throws on an
    // unknown layer id.
    //
    // TWO HIT TESTS, not one, because the layers are two different shapes.
    // The point layers keep the exact-point query — the same hit-test that
    // drives the pointer cursor, so a pin's tappable area is exactly its
    // glyph. The route line gets a slop box, for the reason on
    // ROUTE_TAP_SLOP_PX above.
    //
    // The pins are queried FIRST and win outright, which preserves the
    // priority order the array encodes: a favourite star or a report pin
    // sitting on a route still takes the tap, and the wider box can never
    // let the line outrank one. A route only claims taps nothing else
    // wanted — it is just now able to claim them at all.
    const markerUnderPoint = (point) => {
      const layers = MARKER_EXCLUSION_LAYERS.filter((id) => map.getLayer(id));
      if (!layers.length) return null;

      const pointLayers = layers.filter((id) => !ROUTE_LINE_LAYERS.includes(id));
      if (pointLayers.length) {
        let best = null;
        let bestPriority = Infinity;
        for (const f of map.queryRenderedFeatures(point, { layers: pointLayers })) {
          const priority = MARKER_EXCLUSION_LAYERS.indexOf(f.layer.id);
          if (priority < bestPriority) {
            best = f;
            bestPriority = priority;
          }
        }
        if (best) return best;
      }

      const lineLayers = layers.filter((id) => ROUTE_LINE_LAYERS.includes(id));
      if (!lineLayers.length) return null;
      const slop = ROUTE_TAP_SLOP_PX;
      const box = [
        [point.x - slop, point.y - slop],
        [point.x + slop, point.y + slop],
      ];
      // Topmost first, which for overlapping routes is the one drawn last.
      // The line layers are queried in one call (SNOW-764) so that order
      // is MapLibre's paint order across all of them.
      //
      // SNOW-1735: the first hit is no longer the answer. Where lines run
      // together the box holds several, and the topmost one is not always
      // the one aimed at. pickLine (map_lines_core.js) takes the nearest
      // line, keeps the open one unless another is clearly nearer, and
      // leaves a tie to paint order. One line hit is answered without
      // projecting anything.
      // SNOW-1262: a route still waiting to sync is drawn, not opened — it
      // has no uuid for the route panel to read — so pickLine passes
      // through it.
      const hits = map.queryRenderedFeatures(box, { layers: lineLayers });
      const lines = self.pwaMapLinesCore;
      if (!lines) return hits.find((f) => !(f.properties && f.properties.queued)) || null;
      return lines.pickLine(
        hits,
        point,
        (c) => map.project([c[0], c[1]]),
        isSelectedLine,
      );
    };

    // SNOW-419: tapping a cluster zooms in just far enough to break it apart
    // (the standard MapLibre clustered-source UX) rather than opening a
    // per-report popup. Guarded on the source existing since the overlay is
    // lazy-installed (see installCommunityReportsLayer / ensureOverlayLoaded).
    //
    // SNOW-445: MapLibre (this bundle is v4+) removed the old
    // getClusterExpansionZoom(clusterId, callback) signature — it now takes
    // just the clusterId and RETURNS A PROMISE. The previous callback form was
    // silently ignored, so the easeTo never fired and cluster taps did nothing.
    const activateCommunityCluster = (feature) => {
      const source = map.getSource('community-reports');
      if (!source) return;
      const clusterId = feature.properties.cluster_id;
      source.getClusterExpansionZoom(clusterId)
        .then((zoom) => {
          map.easeTo({ center: feature.geometry.coordinates, zoom });
        })
        .catch(() => {});
    };

    // SNOW-414 / SNOW-499 / SNOW-1519: tapping an *existing* favourite pin
    // opens the place sheet, on every width — at PEEK on a phone, as the
    // inset panel docked left on a desktop, with the "…" menu (Share,
    // Rename, Delete) the body renders (apps/map/place_sheet.py). The small
    // popup a desktop click anchored to the pin until SNOW-1519 showed the
    // name, the saved time and × and nothing else; see
    // docs/decisions/the-map-opens-a-resort-in-the-sheet.md.
    //
    // SNOW-658: the sheet is handed created_at — the raw ISO timestamp off
    // the feature — so an offline sheet still says when the pin was saved
    // without a request.
    //
    // `lngLat` is the pin, for the sheet's leader line (sheet_leader.js), as
    // a resort's is (Hugo, 17 Nov 2026).
    const activateFavourite = (feature) => {
      const props = feature.properties;
      const coords = feature.geometry && feature.geometry.coordinates;
      // SNOW-1608: a saved place opens the place's own sheet, as a pick in
      // search does — the blue dot is the reader's, the sheet the place's.
      if (props.kind === 'place' && props.short_id) {
        openPlace({
          shortId: props.short_id,
          name: props.name || '',
          lngLat: Array.isArray(coords) ? coords.slice(0, 2) : null,
          fly: false,
        });
        return;
      }
      window.pwaPlaceSheet?.open({
        kind: 'favourite',
        id: props.uuid,
        name: props.name || '',
        createdAt: props.created_at || '',
        lngLat: Array.isArray(coords) ? coords.slice(0, 2) : null,
      });
    };

    // ==== SNOW-711: the /map/?favourite=<uuid> deep link ====
    //
    // A favourite's detail card carries a crosshair link to this URL, so
    // "show me where this is" is an ordinary navigation rather than a
    // gesture only available to someone already looking at the map. What
    // the visitor lands on has to be indistinguishable from having tapped
    // the pin themselves, which is why this calls ``activateFavourite``
    // above rather than opening a surface of its own: two paths for one pin
    // drift apart, and the one nobody taps drifts first.
    //
    // The feature is looked up in ``favouritesGeojsonCache``, not through
    // ``queryRenderedFeatures``. The cache is the collection the layer was
    // installed from — the network fetch and the ``pwaMapOverlayCache``
    // offline read-back alike — so the lookup answers identically offline,
    // and it answers for a pin outside the current viewport, which for a
    // pin the visitor is asking to be flown to is the usual case.

    // The reasoning for the number, and the number itself, moved out to
    // ``POINT_FOCUS_ZOOM`` beside ``window.pwaMapFocus`` when the panel
    // rows started framing a pin too. Two constants at 11 would have been
    // one edit away from disagreeing, and there is no reason a favourite
    // reached by link should sit at a different scale from the same
    // favourite reached from its row.
    const FAVOURITE_DEEP_LINK_ZOOM = POINT_FOCUS_ZOOM;

    /**
     * The cached favourite feature carrying ``uuid``, if the collection
     * holds one.
     *
     * @param {string} uuid - The favourite's UUID, as read from the URL.
     * @returns {?object} The GeoJSON feature, or null — the favourite was
     *   deleted, or belongs to someone else and was never in this
     *   collection. Both are ordinary, and neither is worth saying.
     */
    const favouriteFeatureByUuid = (uuid) => {
      const features = favouritesGeojsonCache && favouritesGeojsonCache.features;
      if (!Array.isArray(features)) return null;
      return features.find(
        (feature) => feature && feature.properties && feature.properties.uuid === uuid,
      ) || null;
    };

    /**
     * Read ``?favourite=`` and strip it from the address bar in one step.
     *
     * Consumed rather than merely read. The collection is refetched on
     * every ``snowdesk:favourites-changed``, so a parameter still sitting
     * in the URL would be a standing instruction — renaming a pin an hour
     * later would fly the map back to it. Stripping also means a reload or
     * a shared address bar carries the map the visitor is looking at, not
     * the link they arrived on.
     *
     * @returns {?string} The requested UUID, or null when there is none.
     */
    const consumeFavouriteDeepLink = () => {
      const params = new URLSearchParams(location.search);
      const uuid = params.get('favourite');
      if (!uuid) return null;
      params.delete('favourite');
      const query = params.toString();
      history.replaceState(
        null,
        '',
        location.pathname + (query ? `?${query}` : '') + location.hash,
      );
      return uuid;
    };

    /**
     * Honour a ``/map/?favourite=<uuid>`` arrival: fly to that favourite's
     * pin and open the place sheet a tap on it would have opened.
     *
     * Silent in every case it cannot satisfy. An ineligible visitor reaches
     * this URL only by guessing it (the link is rendered for the owner
     * alone), and a UUID matching nothing is a favourite that has been
     * deleted — telling either of them anything is either a leak or a
     * puzzle, so the map just opens as it otherwise would.
     *
     * @returns {void}
     */
    const openFavouriteDeepLink = () => {
      const uuid = consumeFavouriteDeepLink();
      if (!uuid) return;
      showFavourite(uuid);
    };

    /**
     * Fly to the favourite carrying ``uuid`` and open what a tap on its pin
     * opens.
     *
     * Shared by the ``?favourite=`` deep link above and a pin picked in
     * search (SNOW-1264): both are someone asking to be taken to one
     * specific pin, and two paths to one pin would drift apart.
     *
     * @param {string} uuid - The favourite's UUID.
     * @returns {void}
     */
    // SNOW-1608: the point a place's sheet is open for, marked on the map
    // while it is — a place has no layer of its own. A DOM marker, so a
    // basemap swap (which drops every layer) leaves it where it is.
    /** @type {?maplibregl.Marker} */
    let placeMarker = null;
    // The listed places as search rows (search_core.buildPlaceEntries),
    // filled in place by loadPlaces below, read by search and by the
    // Saved › Places row's open.
    /** @type {Array<Object>} */
    const placeEntries = [];

    /**
     * Mark one place's point, moving the mark there if one is drawn.
     *
     * @param {?Array<number>} lngLat The place's [lng, lat], or null.
     * @returns {void}
     */
    const markPlace = (lngLat) => {
      if (!Array.isArray(lngLat) || typeof maplibregl === 'undefined') return;
      if (!placeMarker) {
        const el = document.createElement('span');
        el.className = 'place-marker';
        el.setAttribute('aria-hidden', 'true');
        el.setAttribute('data-testid', 'place-marker');
        placeMarker = new maplibregl.Marker({ element: el });
      }
      placeMarker.setLngLat(/** @type {[number, number]} */ (lngLat)).addTo(map);
    };

    // The mark goes when the place sheet moves to anything but a place, or
    // closes.
    document.addEventListener('snowdesk:place-sheet-changed', (ev) => {
      const detail = /** @type {CustomEvent} */ (ev).detail;
      if (detail && detail.kind === 'place') return;
      if (placeMarker) placeMarker.remove();
      placeMarker = null;
    });

    /**
     * Take the reader to one listed place: fly to it, mark it and open its
     * sheet (SNOW-1608). A search pick, a Saved › Places row and a tap on a
     * saved place's blue dot all land here.
     *
     * @param {{shortId: string, name?: string, lngLat?: ?Array<number>,
     *   fly?: boolean}} which
     * @returns {boolean} Whether the sheet took it.
     */
    const openPlace = (which) => {
      if (!which || !which.shortId) return false;
      const lngLat = Array.isArray(which.lngLat) ? which.lngLat.slice(0, 2) : null;
      if (lngLat && which.fly !== false) {
        map.flyTo({
          center: /** @type {[number, number]} */ (lngLat),
          zoom: Math.max(map.getZoom(), POINT_FOCUS_ZOOM),
        });
      }
      markPlace(lngLat);
      return !!window.pwaPlaceSheet?.open({
        kind: 'place', id: which.shortId, name: which.name || '', lngLat: lngLat,
      });
    };

    // A Saved › Places row opens a place by short id (map_panel_trail.js).
    // Its point is the saved feature's, or the search row's once read; a
    // place the map holds no point for opens its sheet all the same.
    document.addEventListener('snowdesk:place-open', (ev) => {
      const shortId = ev.detail && ev.detail.short_id;
      if (!shortId) return;
      const features = (favouritesGeojsonCache && favouritesGeojsonCache.features) || [];
      const saved = features.find((f) => f && f.properties && f.properties.short_id === shortId);
      const row = placeEntries.find((entry) => entry.shortId === shortId);
      const lngLat = saved && saved.geometry
        ? saved.geometry.coordinates
        : row ? [row.lon, row.lat] : null;
      openPlace({
        shortId: shortId,
        name: (saved && saved.properties.name) || (row && row.primary) || '',
        lngLat: lngLat,
        fly: false,
      });
      if (lngLat) panIntoView(/** @type {[number, number]} */ (lngLat.slice(0, 2)), 'place-sheet');
    });

    // SNOW-1759: a phone panel that covered a place has closed, so the place
    // comes back (phone_tabs.js), by the path that marks it on the map and
    // with the camera left where it is.
    document.addEventListener('snowdesk:place-return', (ev) => {
      const place = /** @type {CustomEvent} */ (ev).detail;
      if (!place) return;
      if (place.kind === 'resort') openResortSheet(place.id, place.name, place.lngLat);
      else if (place.kind === 'place') {
        openPlace({ shortId: place.id, name: place.name, lngLat: place.lngLat, fly: false });
      } else window.pwaPlaceSheet?.open(place);
    });

    const showFavourite = (uuid) => {
      if (!uuid || !FAVOURITES_ELIGIBLE) return;

      // Someone who followed a link to one specific pin means to see that
      // pin, so an overlay left switched off is switched back on rather
      // than flown to invisibly. This goes through ``showPanelOverlay`` —
      // the same call the panel's own switch makes — because that persists
      // the preference and drives the lazy load. Flipping ``visibility`` by
      // hand would paint layers whose stored preference still said "off",
      // and the next thing to re-read that preference (SNOW-493's
      // overlay-load path, a basemap swap) would switch them off again
      // under a visitor who never touched the switch.
      if (!overlayState.favourites) showPanelOverlay('favourites');

      const flyToFavourite = () => {
        const feature = favouriteFeatureByUuid(uuid);
        if (!feature) return false;
        // Fly first, open second: the camera is already on its way to the
        // pin when its place sheet opens.
        map.flyTo({
          center: feature.geometry.coordinates,
          zoom: FAVOURITE_DEEP_LINK_ZOOM,
        });
        activateFavourite(feature);
        return true;
      };

      // The layer may already be installed by the time this runs — the boot
      // restore is async and this sits late in the ``load`` handler, so
      // both orders happen.
      if (flyToFavourite()) return;

      // Otherwise wait for the install, exactly once. There is no
      // "favourites installed" event, and ``sourcedata`` is what the source
      // itself emits whichever branch of the boot load installed it — the
      // network fetch or the offline cache read-back — which is what makes
      // the deep link work on an offline boot. Following the boot ratings
      // paint above, the loaded check reads ``map.isSourceLoaded`` rather
      // than the event's own flag.
      //
      // It unbinds on the first favourites load it sees, found or not: a
      // UUID absent from that collection will not appear in a later one,
      // and a listener left bound would re-fire on every subsequent
      // ``snowdesk:favourites-changed`` setData.
      const onFavouritesSourceData = (e) => {
        if (e.sourceId !== 'favourites' || !map.isSourceLoaded('favourites')) return;
        map.off('sourcedata', onFavouritesSourceData);
        flyToFavourite();
      };
      map.on('sourcedata', onFavouritesSourceData);
    };

    openFavouriteDeepLink();

    /**
     * Read ``?resort=`` and strip it from the address bar in one step.
     *
     * The resort page's "See on the map" link is ``/map/?resort=<slug>``
     * (SNOW-1155), which flies the camera to the resort. It composes with
     * the sheet-level ``?panel=`` (SNOW-803) — SNOW-807's former "reports
     * near here" link was ``?panel=reports&resort=<slug>``.
     * Consumed for the same reasons ``consumeFavouriteDeepLink`` gives. The
     * resort's sheet then writes ``?resort=`` back as any open does
     * (SNOW-1744, docs/decisions/the-map-address-names-one-selection.md),
     * so a reload reopens it.
     *
     * @returns {?string} The requested resort slug, or null when none.
     */
    const consumeResortDeepLink = () => {
      const params = new URLSearchParams(location.search);
      const slug = params.get('resort');
      if (!slug) return null;
      params.delete('resort');
      const query = params.toString();
      history.replaceState(
        null,
        '',
        location.pathname + (query ? `?${query}` : '') + location.hash,
      );
      return slug;
    };

    /**
     * Honour a ``/?resort=<slug>`` arrival: fly to that resort's pin and
     * open its sheet (SNOW-1161).
     *
     * The resort is resolved by identity in the already-loaded ``resorts``
     * source — its feature ``id`` IS the slug since SNOW-796 — the same
     * shape as the favourite deep link above, so no new camera mechanism
     * and no raw lat/lon in the URL. A slug matching nothing (a renamed
     * or deleted resort) is silent: the map opens as it otherwise would.
     *
     * @returns {void}
     */
    const openResortDeepLink = () => {
      const slug = consumeResortDeepLink();
      if (!slug) return;
      // SNOW-1161: arriving from the resort page opens the resort's sheet
      // too, at PEEK on a phone, so the reader lands on the resort they
      // asked for rather than an unnamed pin. The map opens on today
      // (map-defaults-to-today-not-the-last-rated-day), which is the day
      // the page they came from was showing.
      openResort((props) => props.id === slug);
    };

    openResortDeepLink();

    /**
     * Strip ``?weather=`` from the address bar (SNOW-1603).
     *
     * Consumed for the reasons ``consumeResortDeepLink`` gives: a parameter
     * left in the address bar is a standing instruction, not a record. The
     * rest of the query and the hash stay.
     *
     * @returns {void}
     */
    const consumeWeatherDeepLink = () => {
      const params = new URLSearchParams(location.search);
      if (!params.has('weather')) return;
      params.delete('weather');
      const query = params.toString();
      history.replaceState(
        null,
        '',
        location.pathname + (query ? `?${query}` : '') + location.hash,
      );
    };

    /**
     * Honour a ``/map/?weather=<short_id>`` arrival: fly to that weather
     * point and open its sheet, as a tap on its symbol does (SNOW-1603).
     *
     * The point comes from the server (``#map-weather-deep-link``, read by
     * ``pwaWeatherCore.readWeatherDeepLink``), not from the weather layer,
     * which may not be loaded or may be off with Conditions (SNOW-1586).
     * The sheet opens directly even for a location on a resort pin: a link
     * names a weather point, and the tap's resort redirect is for a tap
     * that could mean either. An id the server did not resolve is silent.
     *
     * @returns {void}
     */
    const openWeatherDeepLink = () => {
      consumeWeatherDeepLink();
      const link = window.pwaWeatherCore?.readWeatherDeepLink(
        document.getElementById('map-weather-deep-link'),
      );
      if (!link || !window.pwaWeatherDetail) return;
      map.flyTo({ center: link.lngLat, zoom: Math.max(map.getZoom(), 11) });
      // The shown day, exactly as a tap passes it (resolveMapTap's
      // 'weather' case), so the sheet and the map agree on the day.
      window.pwaWeatherDetail.open(link.shortId, currentDisplayedDate, link.lngLat);
    };

    openWeatherDeepLink();

    /**
     * Read ``?country=`` and strip it from the address bar (SNOW-1745).
     *
     * Consumed for the reasons ``consumeResortDeepLink`` gives. A code the
     * map does not draw reads as none.
     *
     * @returns {?string} The lowercase country code, or null.
     */
    const consumeCountryDeepLink = () => {
      const params = new URLSearchParams(location.search);
      if (!params.has('country')) return null;
      const code = String(params.get('country') || '').toLowerCase();
      params.delete('country');
      const query = params.toString();
      history.replaceState(
        history.state,
        '',
        location.pathname + (query ? `?${query}` : '') + location.hash,
      );
      return COUNTRY_KEYS.includes(code) ? code : null;
    };

    /**
     * Switch a country's bulletins on as a Layers tap would.
     *
     * The provider's row is clicked, so its tick, the menu's readout, the
     * stored preference, the sync dots and the toggle's own loads are the
     * picker's (map_basemap_picker.js), and a grouped provider (ALBINA)
     * switches every country it publishes for. A page with no picker gets
     * the toggle events directly, one per code, as the picker sends them.
     *
     * @param {string} code A lowercase country code.
     * @returns {void}
     */
    const switchCountryOn = (code) => {
      if (countryState[code]) return;
      const key = overlayKeyForCountry(code);
      const row = document.querySelector(
        `.basemap-menu-item--overlay[data-overlay-key="${key}"]`,
      );
      if (row && row.getAttribute('aria-checked') !== 'true'
        && row.getAttribute('aria-disabled') !== 'true') {
        row.click();
        return;
      }
      for (const each of countryCodesFor(key)) {
        if (countryState[each]) continue;
        document.dispatchEvent(new CustomEvent('snowdesk:country-toggle', {
          detail: { code: each, next: true },
        }));
      }
    };

    /**
     * Honour a ``/map/?country=<code>`` arrival: the homepage's "Open
     * today's map" for one country (SNOW-1745). The country's bulletins
     * are switched on, and once its regions AND its ratings have landed
     * the map frames every region it has. Waiting on both matters: a
     * country boot loaded for its outlines alone has its geometry already,
     * so the geometry's promise settles before there is anything coloured
     * to look at. This runs after the stored camera was restored, so it
     * wins over where the map was left.
     *
     * @returns {void}
     */
    const openCountryDeepLink = () => {
      const code = consumeCountryDeepLink();
      if (!code) return;
      switchCountryOn(code);
      // Geometry first, then the ratings: this call's own paint then
      // reaches every region, whichever toggle or loader asked first.
      ensureCountryLoaded(code).catch(() => {})
        .then(() => loadCountryRatings(code).catch(() => false))
        .then(() => {
          const bbox = self.pwaCountryLoadCore?.countryBounds(
            Object.values(FEATURE_BY_REGION_ID), code,
          );
          if (bbox) focusBounds(bbox, REGION_FIT_MAX_ZOOM);
        });
    };

    openCountryDeepLink();

    /**
     * Read ``?route_share=`` and strip it from the address bar in one step.
     *
     * SNOW-764. Consumed rather than merely read, for the same reasons
     * ``consumeFavouriteDeepLink`` above gives: the routes collection is
     * refetched on every ``snowdesk:routes-changed``, so a parameter left
     * in the URL would be a standing instruction that flew the map back to
     * the shared track every time the user saved or deleted anything. And
     * once the route is claimed, an address bar still naming the share
     * would be a link to a row the user now owns.
     *
     * The TOKEN leaves the URL; it does not leave the session. The
     * redirect that brought the visitor here already recorded it
     * (apps.routes.views.route_share_redirect), which is what keeps the
     * Save control alive across a sign-in round trip after this strip.
     *
     * @returns {?string} The share token, or null when there is none.
     */
    const consumeRouteShareDeepLink = () => {
      const params = new URLSearchParams(location.search);
      const token = params.get('route_share');
      if (!token) return null;
      params.delete('route_share');
      const query = params.toString();
      history.replaceState(
        null,
        '',
        location.pathname + (query ? `?${query}` : '') + location.hash,
      );
      return token;
    };

    /**
     * Read ``?route=<uuid>`` and strip it from the address bar (SNOW-1568).
     *
     * A trip's "The route" lands here: the owner's own route, saved from
     * the trip's recorded line. Consumed for ``consumeRouteShareDeepLink``'s
     * reasons; the read and the strip are ``pwaTripDeepLinkCore``'s,
     * tested on their own.
     *
     * @returns {?string} The route's uuid, or null.
     */
    const consumeOwnedRouteDeepLink = () => {
      const core = self.pwaTripDeepLinkCore;
      if (!core || !core.readRoute) return null;
      const uuid = core.readRoute(location.search);
      if (!uuid) return null;
      // SNOW-1732: the tool to open on it, read before the strip takes it.
      ownedRouteTool = core.readTool ? core.readTool(location.search) : null;
      history.replaceState(null, '', location.pathname + core.stripRoute(location.search) + location.hash);
      return uuid;
    };
    // The ``&tool=`` a ``?route=`` arrival carried (SNOW-1732), or null.
    let ownedRouteTool = null;

    /**
     * Read ``?route_upload=1`` and strip it from the address bar (SNOW-1542).
     *
     * The GPX Explorer's hand-off lands here once it has put the parsed
     * track in the session. Consumed for ``consumeRouteShareDeepLink``'s
     * reasons; the strip itself is ``pwaRouteUploadCore.consume``, tested
     * on its own.
     *
     * @returns {?string} The pending upload's fixed token, or null.
     */
    const consumeRouteUploadDeepLink = () => {
      const core = self.pwaRouteUploadCore;
      if (!core) return null;
      const arrival = core.consume(location.search);
      if (!arrival.present) return null;
      history.replaceState(null, '', location.pathname + arrival.search + location.hash);
      return core.UPLOAD_TOKEN;
    };

    /**
     * Honour a ``/?route_share=<token>`` arrival: frame the shared route
     * and open the popup a tap on its line would have opened.
     *
     * The twin of ``openFavouriteDeepLink``, and deliberately the same
     * shape — including the wait-for-``sourcedata`` dance, which is what
     * makes it work whichever branch of the boot load installs the layer
     * (the network fetch or the offline cache read-back).
     *
     * It calls ``activateRoute`` directly rather than synthesising a tap.
     * That function takes the popup's anchor as an argument because a LINE
     * has no single natural anchor and the tap point is the honest one —
     * but a deep-link arrival HAS no tap, so the bounds centre is used
     * instead. The objection recorded on that function is specifically
     * about overriding a real touch point with a computed one, which does
     * not arise when there was no touch.
     *
     * Silent in every case it cannot satisfy, exactly as the favourite
     * deep link is: an expired share never reaches here (the redirect
     * answers 410 before the map loads), and a token that resolves to no
     * feature means the layer answered without it. Saying anything about
     * either would be a puzzle rather than an explanation.
     *
     * @returns {void}
     */
    const openRouteShareDeepLink = () => {
      // SNOW-1542: a ``?route_upload=1`` arrival is the same arrival, for
      // the pending upload's fixed token. Both are consumed, so neither
      // parameter outlives the first read.
      const shareToken = consumeRouteShareDeepLink();
      const uploadToken = consumeRouteUploadDeepLink();
      // SNOW-1568: and a ``?route=<uuid>`` one — a trip's "The route", the
      // owner's own route, found by its uuid rather than a token.
      const ownedUuid = consumeOwnedRouteDeepLink();
      const token = shareToken || uploadToken;
      if ((!token && !ownedUuid) || !ROUTES_ELIGIBLE) return;
      const matches = (f) =>
        f && f.properties && (token ? f.properties.token === token : f.properties.uuid === ownedUuid);

      // Somebody who followed a link to one specific route means to see
      // it, so an overlay left switched off is switched back on rather
      // than flown to invisibly. Through ``showPanelOverlay`` — the call
      // the panel's own switch makes — because that persists the
      // preference and drives the lazy load; flipping ``visibility`` by
      // hand would paint layers whose stored preference still said "off".
      if (!overlayState.routes) showPanelOverlay('routes');

      const flyToShare = () => {
        const features = (routesGeojsonCache && routesGeojsonCache.features) || [];
        const feature = features.find(matches);
        if (!feature) return false;
        const bounds = readFeatureJson(feature.properties.bounds);
        if (!Array.isArray(bounds) || bounds.length !== 4) return false;
        // activateRoute fits the camera to these same bounds. It used to
        // be handed their centre as a popup anchor, because a deep-link
        // arrival has no tap point to honour; SNOW-973's sheet is docked
        // to the viewport and needs no anchor at all, so the synthesised
        // centre went with the popup.
        activateRoute(feature, { frame: true });
        // SNOW-1732: Edit route or Choose runs, asked for by the arrival.
        const rail = window.pwaRouteRail;
        if (ownedUuid && ownedRouteTool && rail && typeof rail.openTool === 'function') {
          rail.openTool(ownedRouteTool);
          ownedRouteTool = null;
        }
        return true;
      };

      // The layer may already be installed by the time this runs — the
      // boot restore is async and this sits late in the ``load`` handler,
      // so both orders happen.
      if (flyToShare()) return;

      // Otherwise wait for the install, exactly once. It unbinds on the
      // first routes load it sees, found or not: a token absent from that
      // collection will not appear in a later one, and a listener left
      // bound would re-fire on every subsequent ``snowdesk:routes-changed``
      // setData — flying the map back to a route the user has since
      // claimed.
      //
      // It is ALSO unbound by the routes load's own failure branch (see
      // ``dropRouteShareSourceDataListener``): an offline load with nothing
      // cached installs no layer, so the event this waits for never arrives
      // and nothing else would ever release it.
      const onRoutesSourceData = (e) => {
        if (e.sourceId !== 'routes' || !map.isSourceLoaded('routes')) return;
        map.off('sourcedata', onRoutesSourceData);
        routeShareSourceDataListener = null;
        flyToShare();
      };
      routeShareSourceDataListener = onRoutesSourceData;
      map.on('sourcedata', onRoutesSourceData);
    };

    // NOT called here, unlike openFavouriteDeepLink() directly above.
    // ``activateRoute`` and ``readFeatureJson`` are ``const`` arrow
    // functions declared further down this same block, so calling from
    // here would hit their temporal dead zone and throw
    // ("Cannot access 'activateRoute' before initialization") — taking the
    // whole load handler with it. The invocation sits immediately after
    // ``activateMarker``, which is the first point at which everything it
    // reaches exists. Nothing about the timing changes: it is the same
    // synchronous run of the same handler.

    // SNOW-1291: tapping an unclustered community-report pin opens the
    // report's region at its row (below). Only a report with no region to
    // open keeps SNOW-419/SNOW-472's popup: the report's types and a
    // relative time — built via
    // DOM methods (not setHTML) since these values, though server-controlled,
    // don't need string-interpolated HTML.
    //
    // The popup is the field-observation panel's row, in a popup: a bold
    // label over "<region> · <age>", the same two lines in the same order.
    // The region used to be left out here on the grounds that the pin's own
    // position says where the report is — true, but it made the two surfaces
    // read differently for one report, and the panel row names the region
    // anyway. One format, whichever way the user reaches the report.
    //
    // Emits a marker-tapped telemetry signal with only the observation
    // type — no location or identity data.
    const activateCommunityReport = (feature) => {
      const props = feature.properties;
      const coordinates = feature.geometry.coordinates.slice();
      // SNOW-1290: one pin per report, listing every type it ticked —
      // most serious first, as the server orders them. Arrays arrive as
      // JSON text from queryRenderedFeatures (asList).
      const core = window.pwaCommunityReportsCore;
      const types = core.asList(props.types);
      const labels = core.asList(props.type_labels);

      window.pwaTelemetry?.emit('map.community_reports.marker_tapped', {
        observation_type: types[0] || null,
      });

      // SNOW-1291: a report opens its region, at its row in the region's
      // "On the ground" section — the panel a tap on the map already opens,
      // rather than a popup of its own over the terrain. The focus request
      // goes first, so map_region_sheet.js holds it before the selection
      // paints the body. A report outside every region, or in one whose
      // geometry has not loaded, keeps the popup below.
      const regionFeature = props.region_id ? FEATURE_BY_REGION_ID[props.region_id] : null;
      if (regionFeature && regionFeature.id != null && props.submission) {
        // A report the today body does not list (older than its three
        // recent days) lands on the section, as any report outside the
        // window does.
        document.dispatchEvent(new CustomEvent('snowdesk:observation-focus', {
          detail: { submission: props.submission, region_id: props.region_id },
        }));
        if (regionFeature.id === selectedId) window.pwaRegionSheet?.reopen();
        else selectFeature(regionFeature.id, { via: 'observation' });
        return;
      }

      const container = document.createElement('div');
      container.className = 'community-report-popup';

      const typeEl = document.createElement('div');
      typeEl.className = 'community-report-popup__type';
      // Server-translated labels joined by punctuation, so no English
      // reaches the popup from here.
      typeEl.textContent = labels.join(', ');
      container.appendChild(typeEl);

      // Relative time is computed live from the absolute observed_at against
      // Date.now() (formatRelativeTime), so it stays accurate even when the
      // overlay is served from the offline cache — only the pin's short age
      // label is stamped, not this text. observed_at is the instant as
      // recorded, so this reads identically to the same report's row in the
      // field-observation panel.
      //
      // The age goes in a `<time data-relative-time>`, which is
      // static/js/relative_time.js's hook: a popup left open while the user
      // reads the map keeps its age current instead of freezing at the
      // moment it was tapped. Same element, same module, as the panel row.
      const relative = formatRelativeTime(props.observed_at);
      // SNOW-1480: the reader's own report says so first, "You · <region>
      // · <age>", as its row in the region panel does. The word is
      // server-translated (MAP_STRINGS' 'report-mine').
      const mine = props.mine === true;
      if (relative || props.region_name || mine) {
        const metaEl = document.createElement('div');
        metaEl.className = 'community-report-popup__meta';
        if (mine) {
          const mineEl = document.createElement('span');
          mineEl.className = 'community-report-popup__mine';
          mineEl.setAttribute('data-testid', 'community-report-mine');
          mineEl.textContent = MAP_STRINGS['report-mine'];
          metaEl.appendChild(mineEl);
          if (props.region_name || relative) metaEl.append(' · ');
        }
        if (props.region_name) {
          metaEl.append(props.region_name);
          if (relative) metaEl.append(' · ');
        }
        if (relative) {
          const timeEl = document.createElement('time');
          timeEl.setAttribute('datetime', props.observed_at);
          timeEl.setAttribute('data-relative-time', '');
          timeEl.textContent = relative;
          metaEl.appendChild(timeEl);
        }
        container.appendChild(metaEl);
      }

      new maplibregl.Popup({
        closeButton: true,
        closeOnClick: true,
        maxWidth: '240px',
        className: 'community-report-popup-wrapper',
        // Pinned ABOVE the pin: it is a 12px-radius circle centred on the
        // coordinate (SNOW-1290), so lifting the tip by its radius plus a
        // small gap points it down at the pin's edge.
        anchor: 'bottom',
        offset: [0, -16],
      })
        .setLngLat(coordinates)
        .setDOMContent(container)
        .addTo(map);
    };

    /**
     * Read a feature property that may have arrived as JSON text.
     *
     * MapLibre serialises every non-scalar feature property when it hands a
     * feature back from ``queryRenderedFeatures``, so ``properties.bounds``
     * is the array the server sent on some paths and its JSON text on
     * others. Both are accepted; anything unparseable comes back null so
     * the caller can skip that step rather than throw and take the whole
     * tap down with it.
     *
     * @param {*} value - A raw feature property value.
     * @returns {*} The parsed value, or null if it could not be read.
     */
    const readFeatureJson = (value) => {
      if (typeof value !== 'string') return value == null ? null : value;
      try {
        return JSON.parse(value);
      } catch (_err) {
        return null;
      }
    };

    // The shared-route popup's Save control, in both its states. Design
    // tokens only — `bg-status-info-*` is the informational status pair
    // from @theme, the same one static/js/signin_cta.js uses for the four
    // panels' sign-in prompt, so the two read as one treatment. It is not
    // signin_cta.js itself because that builds a prompt-plus-link PAIR and
    // this is one control that is sometimes a button.
    const ROUTE_CLAIM_CTA_CLASS =
      'mt-2 block w-full cursor-pointer rounded-pill bg-status-info-bg ' +
      'px-4 py-2 text-center text-sm font-medium text-status-info-text ' +
      'disabled:cursor-not-allowed disabled:opacity-60';

    /**
     * The CSRF token for the claim POST.
     *
     * Read from the DOM at call time rather than captured: the token input
     * lives in the routes surface's own hidden upload form, which is
     * rendered on the page but is not this IIFE's. Django issues one token
     * per session and it is valid across every form on the page, so any of
     * them answers.
     *
     * @returns {string}
     */
    const routeCsrfToken = () => {
      const input = document.querySelector('input[name="csrfmiddlewaretoken"]');
      return input ? input.value : '';
    };

    /**
     * Build the Save control for a pending (unclaimed) route.
     *
     * SNOW-764. A deep-link recipient arrives on the map with the camera
     * already on the track, so the action has to be where they land and
     * not only in the routes panel, which they would have to know to open.
     * SNOW-1018 moved it from the detail sheet to rail one's identity block
     * (`[data-route-rail-claim]`): a tap opens the rail and no longer the
     * sheet, and a Save one menu press away is a Save most recipients
     * would never find.
     *
     * TWO STATES, AND NEITHER IS "NOTHING". A signed-in viewer gets a
     * button that posts the claim; a signed-out one gets a link to sign
     * in. The control is never hidden: a hidden control reads as a bug,
     * and the whole reason they are looking at this route is that somebody
     * sent it to them.
     *
     * The claim itself is window.pwaShare's, so this and the panel's own
     * HTMX form reach the same endpoint the same way. On success it
     * announces `snowdesk:routes-changed` and closes the rail and any open
     * sheet — the claimed route is an owned route now, and the pending
     * line it was drawn as is replaced by the owned one, which the refetch
     * that event triggers does. A tap on the owned line then opens a rail
     * with the owner's menu.
     *
     * SNOW-1542: a pending UPLOAD (a route carried over from the GPX
     * Explorer, `props.upload`) gets the same control, posting to its own
     * endpoint and signing in back to `/map/?route_upload=1`; which URLs
     * apply is `pwaRouteUploadCore.saveUrlsFor`'s.
     *
     * @param {Object} props The pending feature's properties.
     * @returns {?HTMLElement} The control, or null when there is nothing
     *   to offer (no sign-in URL, no claim endpoint, no token).
     */
    const buildRouteClaimCta = (props) => {
      // SNOW-1733: a line opened from its own link names both its Save
      // (lines:save) and its sign-in, back to `/map/?line=<token>`.
      const linked = !!props.line_token;
      let saveUrls;
      if (linked) {
        saveUrls = { claim: props.save_url || null, signin: props.signin_url || null };
      } else if (self.pwaRouteUploadCore) {
        saveUrls = self.pwaRouteUploadCore.saveUrlsFor(props, {
          claimTemplate: ROUTE_CLAIM_URL_TEMPLATE,
          uploadClaimUrl: ROUTE_UPLOAD_CLAIM_URL,
          signinUrl: ROUTES_SIGNIN_URL,
          uploadSigninUrl: ROUTE_UPLOAD_SIGNIN_URL,
        });
      } else {
        saveUrls = { claim: null, signin: ROUTES_SIGNIN_URL };
      }
      // NO "Shared with you" line above the control. It shipped with one
      // and it said nothing the control below it does not already say —
      // "Sign in to save this route" and "Save route" both state that this
      // is somebody else's route being offered. The row in the panel keeps
      // its own prefix, because a row sits in a list beside owned ones and
      // has only its actions to tell them apart; a popup has no such
      // neighbour and needs no such label.
      //
      // The sign-in link / Save button carry `mt-2` for the popup they were
      // built for; on the rail they sit under the figures line, where the
      // same gap reads correctly.

      // Signed out: the way in, not a dead button. Same treatment the four
      // UGC panels give an ineligible visitor.
      if (!ROUTES_UPLOAD_ELIGIBLE) {
        if (!saveUrls.signin) return null;
        const link = document.createElement('a');
        link.href = saveUrls.signin;
        link.className = ROUTE_CLAIM_CTA_CLASS;
        link.textContent = MAP_STRINGS[linked ? 'line-save-signin' : 'route-save-signin'];
        // SNOW-903: back to this shared route's map url as it is when the
        // link is tapped — the popup and the rail stay open while `?d=`
        // moves under them. An upload's url already names its `next`,
        // which bindNext leaves alone.
        window.snowdeskSigninCta?.bindNext?.(link, saveUrls.signin);
        return link;
      }

      if (!saveUrls.claim || !window.pwaShare) return null;
      const claimUrl = saveUrls.claim;

      const button = document.createElement('button');
      button.type = 'button';
      button.className = ROUTE_CLAIM_CTA_CLASS;
      // SNOW-1562: a carried-over track with times is saved as a tour.
      let keys = self.pwaRouteUploadCore
        ? self.pwaRouteUploadCore.saveStringKeys(props)
        : { save: 'route-save', limit: 'route-save-limit' };
      // SNOW-1733: "Save a copy", whatever the line was.
      if (linked) keys = { save: 'line-save', limit: 'route-save-limit' };
      button.textContent = MAP_STRINGS[keys.save];
      button.addEventListener('click', function () {
        // Disabled for the duration: the claim writes a row, and a second
        // tap while the first is in flight would write a second copy.
        button.disabled = true;
        window.pwaShare
          .claim(claimUrl, routeCsrfToken())
          .then(function (html) {
            window.pwaTelemetry?.emit('map.route.claimed', {});
            // `claimed` for the same reason routes.js's panel claim sets
            // it (SNOW-910): this copy may have beaten the sharer's
            // sampling task, in which case the server has just enqueued
            // sampling for it and the one-shot re-read is what paints it.
            document.dispatchEvent(
              new CustomEvent('snowdesk:routes-changed', {
                detail: { claimed: true },
              }),
            );
            // SNOW-1018: this control sits on the rail now. The rail
            // describes a pending route that no longer exists as such, so
            // it closes; the refetch above redraws it as an owned line.
            window.pwaRouteRail?.close();
            // SNOW-1562: saved as a tour, so the reader lands on Trips.
            if (self.pwaRouteUploadCore?.answeredTour(html)) {
              window.pwaSavedPanel?.openAt('trips');
            }
          })
          .catch(function (resp) {
            button.disabled = false;
            const status = resp && resp.status;
            button.textContent =
              status === 409
                ? MAP_STRINGS[keys.limit]
                : MAP_STRINGS['route-save-failed'];
          });
      });
      return button;
    };

    // SNOW-1230: the example route's note, in the rail's claim slot.
    const ROUTE_EXAMPLE_NOTE_CLASS =
      'mt-2 rounded-sm bg-status-info-bg px-3 py-2 text-meta text-status-info-text';

    /**
     * The example route's line where a pending share's Save would sit
     * (SNOW-1230): it says whose day the conditions are from, and offers no
     * Save, because the example is never claimed onto an account
     * (RouteShareQuerySet.claimable leaves it out).
     *
     * @param {?string} exampleDate The example's day, YYYY-MM-DD.
     * @returns {HTMLElement}
     */
    const buildRouteExampleNote = (exampleDate) => {
      const note = document.createElement('p');
      note.className = ROUTE_EXAMPLE_NOTE_CLASS;
      note.setAttribute('data-route-example-note', '');
      const day = window.pwaExampleGuideCore
        ? window.pwaExampleGuideCore.formatDay(exampleDate || '', document.documentElement.lang)
        : (exampleDate || '');
      note.textContent = self.pwaStrings.interpolate(MAP_STRINGS['route-example-note'], { date: day });
      return note;
    };

    /**
     * The route feature one of its legs belongs to (SNOW-910, for the
     * slope segments that drew a route before SNOW-1017's legs).
     *
     * A leg carries its route's uuid — or, for a pending share, which a
     * non-owner is never handed a uuid for, the share's token (SNOW-1218)
     * — its number and its direction and nothing else
     * — the rail needs the name, the figures and the bbox, and copying
     * those onto every leg to save this lookup would be duplicated string
     * for a tap that happens once.
     *
     * Reads the same cache `activateRoute` hands the rail from, so a leg
     * and the route it opens can never resolve to different routes.
     *
     * @param {?{uuid?: string, token?: string}} props The leg's properties.
     * @returns {?object} The route feature, or null if it is not in the
     *   cache — a deletion landing between the paint and the tap.
     */
    const routeFeatureForLeg = (props) => {
      const uuid = props && props.uuid;
      const token = props && props.token;
      if ((!uuid && !token) || !routesGeojsonCache) return null;
      const features = routesGeojsonCache.features || [];
      return features.find(
        (f) => f && f.properties
          && (uuid ? f.properties.uuid === uuid : f.properties.token === token),
      ) || null;
    };

    // SNOW-687: tapping a saved route opens its detail. It framed the
    // whole track until 2026-10-02 and again from 2026-10-31; since
    // 2026-11-26 it lights the route instead (the "A TAP DOES NOT FRAME"
    // note below). SNOW-1018 CHANGED WHAT "ITS DETAIL" IS. A tap opens rail one
    // — the route's profile cut at its transitions, docked over the map's
    // foot — and ONLY the rail. The rail carries what the sheet's top half
    // used to: the name, the distance/ascent/descent figures and the
    // elevation profile. The route detail sheet (SNOW-973) stayed one press
    // further, behind the rail's "Terrain" menu item, until SNOW-1095
    // removed both: by then it held one line of terrain figures.
    //
    // The rail opens BEFORE the fit, when there is one, so the fit can measure it
    // (`paddingClearingRail`) — otherwise a route's lower end would be
    // drawn behind its own profile.
    //
    // SNOW-973 took the anchor away: the detail was a popup at the tap
    // point and is now viewport-anchored, which is what removed the
    // `lngLat` argument from this function, from activateMarker, and from
    // the share deep link's synthesised bounds centre.
    //
    // Built with createElement, never innerHTML — everything on a route
    // feature that reaches the page is either user-supplied or ours.
    const activateRoute = (feature, { frame = false } = {}) => {
      const props = feature.properties || {};

      // Handed the CACHED feature: the one MapLibre gave the tap is the
      // tile's copy — clipped at tile boundaries and simplified for the
      // current zoom — so a profile drawn from it would be of part of the
      // route. Falls back to the tapped feature when the cache has no
      // entry (a deletion landing between the paint and the tap): the rail
      // still names the route and frames it, over a partial profile.
      const cachedFeature = (routesGeojsonCache?.features || []).find(
        (f) =>
          f && f.properties
          && ((props.uuid && f.properties.uuid === props.uuid)
            || (props.token && f.properties.token === props.token)),
      );

      window.pwaRouteRail?.open(cachedFeature || feature, {
        claim: props.example
          ? buildRouteExampleNote(props.example_date)
          : (props.pending ? buildRouteClaimCta(props) : null),
      });
      // SNOW-1019: follow the new cursor, so its index is drawn on the
      // line and a tap on the line moves it. A pending share has no uuid
      // and is followed by its token (2026-10-02).
      bindRouteCursor(props.pending
        ? { uuid: null, token: props.token || null }
        : { uuid: props.uuid || null, token: null });

      // A TAP DOES NOT FRAME (Hugo, 2026-11-26). It lights the route and
      // dims the rest (bindRouteCursor → selectRoute), and the camera
      // stays where the reader put it, as the GPX Explorer's selection
      // does; Zoom to route frames it on request. This reverses
      // 2026-10-31's "selecting a route frames it, a tap included": the
      // zoom moved the map without saying which line was the one, since
      // every other route stayed as bright. What still frames is an
      // arrival at a route the reader cannot see yet: a share link and
      // the example walkthrough (`frame: true`). A Resume of the
      // walkthrough past its zoom step passes `frame: false`, to keep the
      // reader's close-up.
      //
      // SNOW-972: NO `maxZoom` (frameRouteLine). A micro-region's cap of
      // 10 stopped a route ever reaching a size worth looking at, and the
      // marks drawn ON a route have minzooms of their own;
      // `tests/js/test_map_route_leg_layers.js` holds that invariant
      // against every route mark's own minzoom.
      //
      // SNOW-1018: the padding reserves the rail opened just above,
      // measured now while it is on screen.
      if (!frame) return;
      frameRouteLine(readFeatureJson(props.bounds));
    };

    /**
     * Open the route panel on the trip an arrival drew (SNOW-1213).
     *
     * The same panel a saved route opens — the profile, the cursor and the
     * point card — and READ-ONLY by construction: the trip's feature
     * carries no uuid, so the panel shows no "…" menu (every item in it is
     * an owner action) and fetches no terrain rows (owner-scoped). That is
     * the right answer twice over: the reader may not own the route, and a
     * trip's track is a snapshot, which a rename or a delete of the source
     * route would not reach anyway. No camera move: the reader tapped a
     * line they can see, which the arrival already framed.
     *
     * @returns {void}
     */
    const activateTripRoute = () => {
      const route = tripRouteFeature();
      if (!route) return;
      // SNOW-1733: a line opened from its own link offers Save a copy in
      // the claim slot, as a shared route's pending line does.
      const props = route.properties || {};
      window.pwaRouteRail?.open(route, {
        claim: props.line_token ? buildRouteClaimCta(props) : null,
      });
      bindRouteCursor({ trip: true });
    };

    /**
     * Place the point where a route was tapped (SNOW-1019, 2026-10-02).
     *
     * A tap on a route's line means "here": it places the point at the
     * sample nearest the tap, and the panel's point header reads it. When
     * the route's panel is not open yet, activateMarker opens it first and
     * calls this again, so ONE tap opens the panel with the point already
     * placed. No re-framing either way: the reader is pointing at a place
     * on a track already in view.
     *
     * Only a tap writes the index. The mouse hovering the line used to move
     * the point too, and was removed with leg selection (2026-10-02): a
     * point that followed the mouse could not be left where it was clicked
     * while the mouse went to the panel's wheel to clear it.
     *
     * @param {object} feature The tapped line feature.
     * @param {?{x: number, y: number}} point The tap, in screen px.
     * @returns {boolean} True when the tap was taken here — the route's
     *   panel is open and following this route.
     */
    const tapOpenRoute = (feature, point) => {
      if (!point || !isOpenLine(feature)) return false;
      // The line was hit within the tap slop, so the nearest sample is on
      // it however long the segments are at this zoom: no distance cap.
      const index = routeSampleAt(point);
      if (index === null) return true;
      // SNOW-1536: while the route is being edited a tap on its line moves
      // the cut, not the point (static/js/route_edit.js).
      if (window.pwaRouteEdit && window.pwaRouteEdit.active()) {
        window.pwaRouteEdit.moveCutToIndex(index);
        return true;
      }
      // SNOW-1537: an ordinary point, so a stop selected on the profile
      // gives way to it, even on the stop's own segment.
      releaseRouteStop();
      mapWritesRouteIndex = true;
      try {
        routeCursorTarget.cursor.setIndex(index);
      } finally {
        mapWritesRouteIndex = false;
      }
      return true;
    };

    // SNOW-1536: an edit or a Restore answered the route as it now is. It
    // replaces the cached copy, so the cursor binds to the new line, and
    // the panel reopens on it where the reader already is. The refetch the
    // edit also announces (snowdesk:routes-changed) redraws the layers.
    document.addEventListener('snowdesk:route-edited', (event) => {
      const feature = event.detail && event.detail.feature;
      // SNOW-1562: a tour's edit answers the trip's route Feature. It
      // replaces the arrival's cached copy and the line drawn from it, and
      // the panel reopens on it, as a route's does.
      // SNOW-1732: a plan's line edits too (an untimed upload into it); its
      // answer has no trip_kind but says it is the trip's line.
      const props = (feature && feature.properties) || {};
      if (props.trip_kind === 'tour' || props.trip_line === true) {
        replaceTripRouteFeature(feature);
        activateTripRoute();
        // SNOW-1731: the trip's line at rest (and its offline copy) is the
        // trip lines feed's, which still holds the line before the edit,
        // and would draw it again once the sheet closes. Read it again.
        if (overlayLoaded.routes || overlayLoaded.your_season) loadTripLines();
        return;
      }
      const uuid = feature && feature.properties && feature.properties.uuid;
      if (!uuid) return;
      if (routesGeojsonCache && Array.isArray(routesGeojsonCache.features)) {
        routesGeojsonCache = {
          ...routesGeojsonCache,
          features: routesGeojsonCache.features.map(
            (f) => (f && f.properties && f.properties.uuid === uuid ? feature : f),
          ),
        };
      }
      activateRoute(feature, { frame: false });
    });

    // SNOW-1563: Trip notes saved, a GPX uploaded into the trip (a new
    // line) or an observation filed for it or deleted (its list). Since
    // SNOW-1569 nothing closes a plan: it counts as a trip while it holds
    // notes, an observation or a timed GPX, so any of these may turn it
    // into a trip or back into a plan. Read the arrival's
    // trip again, redraw its line and, if its panel is open, reopen the
    // panel on it. The panel's Add observation coming back reopens it
    // whether or not it is open.
    // trips:notes and trips:upload name the trip; another trip's is not
    // the one drawn here, and an arrival by link (no uuid URL) has none.
    const refreshTripRoute = async (event) => {
      const trip = event.detail && event.detail.trip;
      if (!tripRouteFetchUrl || !trip || !tripRouteFetchUrl.includes(String(trip))) return;
      let collection = null;
      try {
        const response = await fetch(tripRouteFetchUrl, { credentials: 'same-origin' });
        if (!response.ok) return;
        collection = await response.json();
      } catch (err) {
        return;
      }
      const route = ((collection && collection.features) || []).find(
        (f) => f && f.properties && f.properties.kind === 'route',
      );
      if (!route) return;
      const wasOpen = !!window.pwaRouteRail?.isOpen?.() && !!routeCursorTarget?.trip;
      replaceTripRouteFeature(route);
      if (wasOpen || event.type === 'snowdesk:trip-panel-return') activateTripRoute();
    };
    document.addEventListener('trip-notes-saved', refreshTripRoute);
    document.addEventListener('trip-line-changed', refreshTripRoute);
    // A queued report filed for the trip has replayed (trips_panel.js), or
    // an observation of the trip's was deleted (observations:delete answers
    // HX-Trigger with the trip, SNOW-1569).
    document.addEventListener('snowdesk:trip-observations-changed', refreshTripRoute);
    // Hugo, 2026-11-26: the panel's Add observation is done, filed or
    // cancelled (route_rail.js): the panel opens again on the trip, read
    // afresh, so its list holds what was filed.
    document.addEventListener('snowdesk:trip-panel-return', refreshTripRoute);

    // SNOW-1019: a reader dragging the map is not to be fought by a pan
    // that keeps the cursor in view (keepRouteCursorInView).
    map.on('dragstart', () => { mapDragging = true; });
    map.on('dragend', () => { mapDragging = false; });

    // Dispatch a marker the exclusion zone claimed to its activation, by
    // layer. No tap coordinate: it was here for the route alone, whose
    // popup had to be anchored somewhere the user had actually touched,
    // and SNOW-973 replaced that popup with a docked sheet.
    const activateMarker = (feature, point) => {
      switch (feature.layer.id) {
        case 'community-reports-clusters':
          activateCommunityCluster(feature);
          break;
        case 'favourites-pin':
          activateFavourite(feature);
          break;
        case 'community-reports-point':
          activateCommunityReport(feature);
          break;
        case 'routes-line':
          if (tapOpenRoute(feature, point)) break;
          activateRoute(feature);
          tapOpenRoute(feature, point);
          break;
        // SNOW-1017: a tap on a leg opens the route it belongs to (SNOW-910
        // did the same for a slope segment). The leg carries the uuid (a
        // pending share's token, SNOW-1218) and its number and nothing else — the rail needs the name, the
        // figures and the bbox — so the route feature is looked up before
        // activation, and the point is placed once it is open. A miss is
        // silent: better no rail than a rail about the wrong route.
        case 'routes-leg-climb':
        case 'routes-leg-descent':
        // From z14 a sampled route is drawn by its slope segments, which
        // carry the same identity and resolve the same way.
        case 'routes-slope-line':
        case 'routes-slope-unknown':
        // A lift ride is the route's only line between its stations, and
        // carries the same identity.
        case 'routes-lift': {
          if (tapOpenRoute(feature, point)) break;
          const route = routeFeatureForLeg(feature.properties);
          if (!route) break;
          activateRoute(route);
          tapOpenRoute(feature, point);
          break;
        }
        default:
          // SNOW-1731: a trip's line at rest opens the trip's own sheet,
          // where the reader is: no date move, no framing. A trip whose
          // route.geojson cannot be read (offline, and not held) has no
          // sheet to open, so the tap frames its line instead, as a press
          // on its row in Saved does, rather than doing nothing.
          if (TRIP_LINES_TAP_LAYERS.includes(feature.layer.id)) {
            const uuid = feature.properties && feature.properties.trip_uuid;
            if (uuid && window.pwaTripOpener) {
              const frameTripLine = () => {
                const lines = self.pwaMapLinesCore;
                frameRouteLine(lines ? lines.tripLineBounds(tripLinesCache, String(uuid)) : null);
              };
              window.pwaTripOpener.open(String(uuid), { moveDate: false, frame: false })
                .then((drawn) => {
                  if (!drawn) frameTripLine();
                })
                .catch(frameTripLine);
            }
            break;
          }
          // SNOW-1278: the open tour, the same way.
          if (TOUR_ROUTE_TAP_LAYERS.includes(feature.layer.id)) {
            if (tapOpenRoute(feature, point)) break;
            activateTourRoute();
            tapOpenRoute(feature, point);
            break;
          }
          // SNOW-1213: the trip an arrival drew opens the same panel, with
          // the point placed where the tap landed.
          if (!TRIP_ROUTE_TAP_LAYERS.includes(feature.layer.id)) break;
          if (tapOpenRoute(feature, point)) break;
          activateTripRoute();
          tapOpenRoute(feature, point);
      }
    };

    // SNOW-764: honour a ``/?route_share=<token>`` arrival. Declared far
    // above beside the favourite deep link it mirrors; invoked HERE because
    // everything it reaches — activateRoute, readFeatureJson — is declared
    // between the two points. See its own note for why.
    openRouteShareDeepLink();

    // SNOW-1230: open a pending share's route by its token — the example
    // walkthrough's Resume. Framed as a share arrival is unless `frame` is
    // false (a Resume past the zoom step keeps the reader's close-up).
    // Returns false when the routes layer does not hold it (yet).
    /**
     * Open a route's sheet by its uuid, or a pending row's token
     * (SNOW-1731: a press on its row in Saved → Routes). Lit as a tap
     * lights it, and framed unless `frame` is false.
     *
     * @param {string} id The route's uuid, or a pending share's token.
     * @param {{frame?: boolean}} [options]
     * @returns {boolean} False when the routes layer does not hold it.
     */
    const openRoute = (id, { frame = true } = {}) => {
      const key = String(id || '');
      if (!key) return false;
      const feature = ((routesGeojsonCache && routesGeojsonCache.features) || []).find(
        (f) => f && f.properties
          && (f.properties.uuid === key || (!f.properties.uuid && f.properties.token === key)),
      );
      if (!feature) return false;
      if (!overlayState.routes) showPanelOverlay('routes');
      activateRoute(feature, { frame });
      return true;
    };
    window.pwaRouteOpener = Object.freeze({
      open: openRoute,
      /**
       * SNOW-1743: wait until the routes layer holds a route the server
       * has only just written (Save as line's View), without opening it:
       * at once if it holds it, else once the routes read the write
       * started has landed, else after one more read (or the first load,
       * with the overlay never loaded). The caller opens it with `open`,
       * after checking nothing changed while it waited.
       *
       * @param {string} id The route's uuid.
       * @returns {Promise<boolean>} False when it still cannot be found,
       *   or the read failed.
       */
      whenReady: (id) => {
        const key = String(id || '');
        const holds = () => !!key && ((routesGeojsonCache && routesGeojsonCache.features) || []).some(
          (f) => f && f.properties && f.properties.uuid === key,
        );
        if (holds()) return Promise.resolve(true);
        return Promise.resolve(latestRoutesRead)
          .then(() => {
            if (holds()) return true;
            const read = overlayLoaded.routes
              ? refreshPanelOverlay('routes')
              : ensureOverlayLoaded('routes');
            return Promise.resolve(read).then(holds);
          })
          .catch(() => false);
      },
      openShare: (token, { frame = true } = {}) => {
        const feature = ((routesGeojsonCache && routesGeojsonCache.features) || []).find(
          (f) => f && f.properties && f.properties.token === token,
        );
        if (!feature) return false;
        if (!overlayState.routes) showPanelOverlay('routes');
        activateRoute(feature, { frame });
        return true;
      },
      // Re-frame the open share around whatever now covers the map — the
      // walkthrough's bar, once it has appeared over a route already framed.
      frame: (token) => {
        const feature = ((routesGeojsonCache && routesGeojsonCache.features) || []).find(
          (f) => f && f.properties && f.properties.token === token,
        );
        const bounds = feature ? readFeatureJson(feature.properties.bounds) : null;
        if (!Array.isArray(bounds) || bounds.length !== 4) return false;
        map.fitBounds([[bounds[0], bounds[1]], [bounds[2], bounds[3]]], {
          padding: beyondCameraPadding(paddingClearingRail()),
          duration: 400,
        });
        return true;
      },
      // SNOW-1244: the open route's slope per cursor segment, for the
      // walkthrough to choose where to place the point and where "Show me"
      // flies. Empty for a route with no slope record.
      slopeAngles: () => {
        const slope = routeCursorTarget && routeCursorTarget.slope;
        return slope && Array.isArray(slope.angles) ? slope.angles.slice() : [];
      },
      // SNOW-1244: put the open route's point at `index` — the walkthrough
      // starts with one placed, so its first ask is a single drag — and,
      // given a `zoom`, fly in on it there ("Show me"), clear of the panel.
      // The map writes the index, so the cursor's own keep-in-view pan does
      // not fight the flight. The padding keeps the walkthrough's bar clear
      // too, wherever it sits. False with no open route or no such point.
      showPoint: (index, zoom) => {
        if (!routeCursorTarget) return false;
        releaseRouteStop();
        mapWritesRouteIndex = true;
        try {
          routeCursorTarget.cursor.setIndex(index);
        } finally {
          mapWritesRouteIndex = false;
        }
        const point = routeCursorFeature(index);
        if (!point) return false;
        if (typeof zoom === 'number') {
          map.easeTo({
            center: point.geometry.coordinates,
            zoom: zoom,
            padding: paddingClearingRail(),
            duration: 900,
          });
        }
        return true;
      },
    });

    // Hugo, 2026-11-25: a Trips row in Saved opens the trip ON THE MAP
    // (static/js/trips_panel.js), drawn and framed as the arrival below
    // draws it, with its panel open, and with no page load. The address bar is left alone, as an arrival leaves it once
    // stripped and as a route opened from Saved leaves it: a trip on the
    // map is transient. Published here, with the arrival, because the
    // style has to be ready for the source it adds.
    //
    // SNOW-1579: showTripRoute opens the trip's panel itself through this,
    // which is declared in this handler while it is declared at IIFE level.
    tripSheetOpeners = Object.freeze({
      trip: activateTripRoute,
    });
    window.pwaTripOpener = Object.freeze({
      /**
       * @param {string} uuid The trip's uuid.
       * @param {{moveDate?: boolean, frame?: boolean}} [options] SNOW-1731:
       *   a tap on the trip's line or its row in Saved → Routes passes
       *   `moveDate: false`, leaving the day where it is; a tap passes
       *   `frame: false` too. Both true by default.
       * @returns {Promise<boolean>} Whether the trip was drawn.
       */
      open: (uuid, options) => {
        const core = self.pwaTripDeepLinkCore;
        const link = core ? core.read('?trip=' + encodeURIComponent(String(uuid || ''))) : null;
        const url = link ? core.endpointFor(link, TRIP_ROUTE_URL_TEMPLATES) : null;
        if (!url) return Promise.resolve(false);
        // Its panel, as a tap on its line opens it.
        return showTripRoute(url, options || {});
      },
      /**
       * SNOW-1742: move the date row to a recording's day, read from the
       * trip lines held (read, or the copy kept offline), so Your season
       * draws it. For a Recorded row whose sheet cannot be read (offline):
       * no sheet opens, so the day is committed as a pick is, and neither
       * Routes nor Your season is switched or written.
       *
       * @param {string} uuid The trip's uuid.
       * @returns {Promise<boolean>} Whether the day was moved.
       */
      revealRecordedDay: async (uuid) => {
        const data = tripLinesCache
          || (await window.pwaMapOverlayCache?.getOverlay('trip_lines'))
          || null;
        const feature = ((data && data.features) || []).find((f) => {
          const props = f && f.properties;
          return !!props && props.kind === 'recorded'
            && String(props.trip_uuid) === String(uuid)
            && typeof props.date === 'string' && DATE_KEY_RE.test(props.date);
        });
        if (!feature) return false;
        scrubTo(feature.properties.date);
        // Drawn from the held lines once Your season's load has them.
        if (overlayState.your_season) ensureOverlayLoaded('your_season');
        return true;
      },
    });

    // SNOW-828: and a ``/?trip=`` / ``/?trip_share=`` one. Declared at IIFE
    // level beside installTripRouteLayers rather than up here, because
    // unlike its route-share sibling it reaches no popup machinery — but
    // invoked from the same place and for the same reason: inside ``load``
    // the style is ready to take the source it adds. NOT awaited, since it
    // fetches and nothing below may wait on a network round trip. After
    // window.pwaTripOpener is published, which an ``&observe=1`` arrival
    // opens the trip through (SNOW-1570).
    openTripDeepLink();

    // Double-click zooms to the region — a single click only selects it —
    // and prevents the default map double-click zoom so we control the target.
    map.on('dblclick', 'regions-fill', (e) => {
      // Past REGION_SELECT_MAXZOOM a region is not a tap target, so a
      // double-click is the map's own zoom-in rather than a zoom back OUT
      // to the region's bounds.
      if (!regionsSelectableAt(map.getZoom())) return;
      e.preventDefault();
      if (!e.features.length) return;
      const feature = FEATURE_BY_ID[e.features[0].id];
      if (feature) zoomToFeatureBounds(feature);
    });

    // SNOW-314: clicks that originate on an overlaid UI control (the
    // scrubber/timeline, legend, search/basemap cluster, intro card, help
    // coachmark) are not map-area taps — they must never select or deselect
    // a region. Without this guard a scrub-tap would read as an empty-map
    // click and drop the selection. SNOW-457 added #map-help-overlay — the
    // coachmark tooltip's Back/Next/Skip buttons sit over the map, same
    // reasoning as the other overlays.
    //
    // SNOW-1585: it reads the DOM event, not the point, so it sits beside
    // resolveMapTap rather than inside it; the click and the hover pointer
    // both ask it first.
    const isOverlayControlEvent = (originalEvent) => {
      const tgt = originalEvent && originalEvent.target;
      return !!(
        tgt && tgt.closest &&
        tgt.closest('.season-scrubber, #map-utility-cluster, #map-controls-br, #map-legend, #map-intro, #map-help-overlay')
      );
    };

    // SNOW-445: one place decides what a tap on the map means — region,
    // resort, marker or empty area — with no cross-handler ordering races.
    // SNOW-1585 split that decision out of the click handler so the hover
    // pointer can ask the same question: resolveMapTap(point) says what a
    // tap at `point` would do and changes nothing; the click handler below
    // acts on the answer. `target` is true when the tap would open or
    // select something, which is exactly where the pointer shows. A new
    // tap target joins here and gets the pointer with it.
    //
    // Priority: markers (exclusion zone) > weather symbol > ski tour >
    // open route (closes) > wildlife rest zone (SNOW-1384) > resort pin >
    // region fill > empty-area deselect.
    //
    // Kinds: 'marker', 'weather', 'tour', 'close-route', 'rest-zone',
    // 'deselect', 'none', 'reopen', 'resort', 'close-surfaces', 'region'.
    const resolveMapTap = (point) => {
      // SNOW-445: a tap on a marker glyph owns the tap outright — activate it
      // and never fall through to region select/deselect. This is what stops a
      // favourite/observation tap from also selecting (and popping the tooltip
      // of) the region underneath it. Markers stay tappable during timelapse
      // playback, matching the pre-consolidation behaviour.
      const marker = markerUnderPoint(point);
      if (marker) return { kind: 'marker', target: true, marker };

      // SNOW-761: a weather symbol owns its tap the same way a marker does,
      // and is checked in the same place — before the region fill, so a
      // tap on a symbol does not also select the region under it. The
      // symbol IS the tap target: `icon-text-fit` is gone, so the hit box
      // is the label's own extent, which is what the user aimed at.
      //
      // `collapseToLowest` means the feature under the cursor may stand for
      // several stations. Its `short_id` is the one that survived the
      // collapse — the lowest — which is the reading the symbol is drawing,
      // so the sheet answers for the same place the map showed. The feed
      // carries the opaque short id, never the pk (SNOW-797).
      //
      // A symbol standing on a resort pin is not a second thing: the pin IS
      // that station (Resort.location), and the symbol is the resort's own
      // weather set beside it (see the layer's `text-anchor`). So it opens
      // the resort, whose sheet carries the forecast, and the tap goes on
      // down the resort path below — route close, playback guard and all.
      // A resort pin under any other symbol outranks it too: the pin is the
      // smaller target of the two.
      let resortFromWeather = null;
      if (map.getLayer('weather-point')) {
        const weatherHit = map.queryRenderedFeatures(point, {
          layers: ['weather-point'],
        })[0];
        const resortUnder = weatherHit && map.getLayer('resorts-pin')
          ? map.queryRenderedFeatures(point, { layers: ['resorts-pin'] })[0]
          : null;
        // A resort with no slug yet (a row the slug backfill has not
        // reached) feeds `id: null`, projected to '' — it has no sheet to
        // open, so its symbol keeps the weather-detail tap.
        if (weatherHit && weatherHit.properties.at_resort && weatherHit.properties.resort_id) {
          resortFromWeather = {
            properties: {
              id: weatherHit.properties.resort_id,
              name: weatherHit.properties.resort_name,
            },
            // The symbol stands on the resort's pin: the leader's point.
            geometry: weatherHit.geometry,
          };
        } else if (weatherHit && !resortUnder) {
          return { kind: 'weather', target: true, weather: weatherHit };
        }
      }

      // SNOW-1278: with "Find a route"'s tours on the map, a tap on a tour
      // line or a summit opens it — a list, or the tour — and nothing
      // under it. Before the open-route close below, so a reader looking
      // at one tour can tap the next.
      if (window.pwaSkiTours?.hit?.(point)) return { kind: 'tour', target: true };

      // SNOW-1065: with a route open, a tap on the map that no marker and no
      // weather symbol took clears the route and the point together — the
      // panel closes — and does nothing else. The tap was aimed at leaving
      // the route, not at a region, and a region selected under the panel
      // would be a change the reader cannot see.
      //
      // A resort pin is the exception (2026-10-19): it is a thing on the
      // map like a marker or a weather symbol, which already take their
      // tap with a route open, so a tap on one opens it there and then
      // rather than spending the first tap on closing the route.
      if (window.pwaRouteRail?.isOpen?.()) {
        const resortHit = resortFromWeather || (map.getLayer('resorts-pin')
          ? map.queryRenderedFeatures(point, { layers: ['resorts-pin'] })[0]
          : null);
        const resort = resortHit && !IS_PLAYING ? resortHit : null;
        return { kind: 'close-route', target: !!resort, resort };
      }

      // No marker claimed the tap. Resolve region intent from the fill layer
      // and the resort pins. SNOW-235: both are lazy-installed, so filter to
      // present layers — queryRenderedFeatures throws on an unknown layer id.
      const layers = ['regions-fill', 'resorts-pin']
        .filter((id) => map.getLayer(id));
      const features = layers.length
        ? map.queryRenderedFeatures(point, { layers })
        : [];

      // SNOW-1384: a tap inside a wildlife rest zone opens the zone, and
      // the region under it is not selected as well. A resort pin over the
      // zone outranks it, as it outranks the region: the pin is the smaller
      // target. Before the empty-map deselect below, because a zone can sit
      // outside every region the map draws. Not during playback, which
      // changes no selection either.
      const resort = resortFromWeather
        || features.find((f) => f.layer.id === 'resorts-pin');
      if (!resort && !IS_PLAYING && window.pwaRestZones?.hit?.(point)) {
        return { kind: 'rest-zone', target: true };
      }

      // Genuine tap on empty map area (outside any region) — deselects the
      // region (greys the ribbon, drops the readout to date-only, removes the
      // highlight) and closes the place sheet. Runs even during playback.
      if (features.length === 0 && !resortFromWeather) return { kind: 'deselect', target: false };

      const region = features.find((f) => f.layer.id === 'regions-fill');
      // A tap on the region already selected, with its sheet closed,
      // reopens the sheet at ANY zoom (2026-10-19): the selection is not
      // changed, which is the rule past REGION_SELECT_MAXZOOM, but a region
      // the reader can see outlined is one they can get back to. With the
      // sheet open the tap falls through as before.
      const reopens = !!region && region.id === selectedId
        && !!window.pwaRegionSheet?.canReopen?.();

      // A region or resort was tapped. Timelapse playback suppresses selection
      // changes (mirrors the old regions-fill IS_PLAYING guard), and since
      // SNOW-1585 the selected region's sheet does not reopen either (Hugo,
      // 29 Nov 2026): during playback no region answers a click, so none
      // shows the pointer.
      if (IS_PLAYING) return { kind: 'none', target: false };

      // SNOW-499: a resort pin opens the resort rather than proxying to the
      // parent region's selection (former SNOW-78 behaviour). Since
      // SNOW-1161 that is the place sheet on every width; its bulletin
      // button is the path on to the region's day.
      if (resort) return { kind: 'resort', target: true, resort };

      if (reopens) return { kind: 'reopen', target: true };

      // Past REGION_SELECT_MAXZOOM a region is too big to see, so a tap on
      // one selects nothing and deselects nothing — the region in hand
      // stays in hand (Hugo, 18 Oct). It only closes the place sheet or
      // popup, as any tap on the map does.
      if (!regionsSelectableAt(map.getZoom())) return { kind: 'close-surfaces', target: false };

      return { kind: 'region', target: true, region };
    };

    // SNOW-445: single map click dispatcher. MapLibre fires this generic
    // (non-layer-scoped) click after any layer-scoped handlers, and — unlike
    // layer-scoped handlers — it also fires for synthetic MAP.fire('click')
    // calls, so it is the one reliable seam for both real taps and the e2e
    // harness. It asks resolveMapTap what the tap means and does that.
    map.on('click', (e) => {
      // SNOW-1256: while a route is being drawn, a tap on the map is a
      // waypoint and nothing else — route_draw.js owns it. Without this a
      // click would also open the region under it.
      if (window.pwaRouteDraw && window.pwaRouteDraw.isActive()) return;
      if (isOverlayControlEvent(e.originalEvent)) return;
      // SNOW-1616: a tap on a place-review dot is map_edit_places.js's alone.
      if (window.pwaEditPlaces && window.pwaEditPlaces.claims(e)) return;
      // SNOW-1741: while a recording is edited, a tap on one of its legs
      // selects it (static/js/recording_edit.js).
      if (window.pwaRecordingEdit && window.pwaRecordingEdit.claims(e)) return;

      const tap = resolveMapTap(e.point);
      switch (tap.kind) {
        case 'marker':
          activateMarker(tap.marker, e.point);
          return;
        case 'weather':
          // The coordinate rides along for the sheet's leader line
          // (sheet_leader.js), which points from the sheet to it.
          window.pwaWeatherDetail?.open(
            tap.weather.properties.short_id, currentDisplayedDate,
            tap.weather.geometry.coordinates.slice(0, 2),
          );
          return;
        case 'tour':
          window.pwaSkiTours.tap(e.point);
          return;
        case 'close-route':
          window.pwaRouteRail.close();
          if (tap.resort) {
            closeMapDetailSurfaces();
            openResortFeature(tap.resort);
          }
          return;
        case 'rest-zone':
          window.pwaRestZones.tap(e.point);
          return;
        case 'deselect':
          deselectRegion();
          return;
        case 'reopen':
          if (window.pwaRegionSheet.reopen()) closeMapDetailSurfaces();
          return;
        case 'resort':
          openResortFeature(tap.resort);
          return;
        case 'close-surfaces':
          closeMapDetailSurfaces();
          return;
        case 'region':
          // Tapping the region that is already selected deselects it — the
          // same end state as an empty-canvas tap, without hunting for a gap
          // in the choropleth to tap.
          if (tap.region.id === selectedId) {
            deselectRegion();
            return;
          }
          // SNOW-499: close any resort/favourite place sheet so it does not
          // linger over a region the user has moved on from.
          closeMapDetailSurfaces();
          selectFeature(tap.region.id, { via: 'tap' });
          return;
        default:
          // 'none': a tap during playback that changes no selection.
          return;
      }
    });

    // SNOW-1585: the pointer shows exactly where a click would open
    // something, because it asks resolveMapTap — the click's own question.
    // It replaced twelve per-layer mouseenter/mouseleave handlers that
    // covered six layers and had drifted from the click: a route line is
    // hit with an 8px box, and tours and rest zones decide their own taps,
    // so none of them ever showed a pointer. One resolve per animation
    // frame, however fast the mouse moves. While a route is drawn the
    // hover stands down and leaves route_draw.js's cursor alone, and it
    // only ever clears a pointer it set itself, so a staff editor's own
    // layer cursor (map_edit_resorts.js) is not wiped.
    let hoverEvent = null;
    let hoverFrame = 0;
    let hoverSetPointer = false;
    const setHoverPointer = (on) => {
      const style = map.getCanvas().style;
      if (on) {
        style.cursor = 'pointer';
        hoverSetPointer = true;
      } else if (hoverSetPointer) {
        style.cursor = '';
        hoverSetPointer = false;
      }
    };
    const applyHoverPointer = () => {
      hoverFrame = 0;
      const e = hoverEvent;
      hoverEvent = null;
      if (!e) return;
      if (window.pwaRouteDraw && window.pwaRouteDraw.isActive()) return;
      setHoverPointer(!isOverlayControlEvent(e.originalEvent) && resolveMapTap(e.point).target);
    };
    map.on('mousemove', (e) => {
      hoverEvent = e;
      if (!hoverFrame) hoverFrame = window.requestAnimationFrame(applyHoverPointer);
    });
    map.on('mouseout', () => {
      hoverEvent = null;
      if (hoverFrame) window.cancelAnimationFrame(hoverFrame);
      hoverFrame = 0;
      if (window.pwaRouteDraw && window.pwaRouteDraw.isActive()) return;
      setHoverPointer(false);
    });

    // ---- History wiring (SNOW-39) ----
    //
    // Resolve the current ``location.hash`` against ``FEATURE_BY_REGION_ID``.
    // Returns the numeric feature id when the hash names a known region,
    // ``null`` when the hash is absent or names a region we don't have.
    // Reuses ``REGION_ID_RE`` so the hash, the GeoJSON-id check, and the
    // CTA href validation all share one definition of "a valid region id".
    const featureIdFromHash = () => {
      const regionID = location.hash.slice(1);
      if (!regionID || !REGION_ID_RE.test(regionID)) return null;
      const feature = FEATURE_BY_REGION_ID[regionID];
      // SNOW-812: a miss here means the region is not in the GeoJSON this
      // page loaded — usually because its country's feeds never arrived
      // (see the `country.load` line), which offline is entirely silent.
      // The map simply does not move, and there is nothing else on the
      // page that says why.
      window.pwaDebugLog?.record('map', 'hash.resolve', {
        regionID,
        found: !!feature,
        known: Object.keys(FEATURE_BY_REGION_ID).length,
      });
      return feature ? feature.id : null;
    };

    // popstate fires on browser back/forward. We do not push during this
    // handler (selectFeature is called with urlMode='mark' so it just
    // records that our hash is the active entry), and ``clearTooltip``
    // takes the ``popstateInProgress`` branch so it doesn't re-pop.
    window.addEventListener('popstate', (event) => {
      popstateInProgress = true;
      try {
        const numericId = featureIdFromHash();
        if (numericId !== null) {
          // Entries we pushed via syncUrlForRegion carry { popup: regionID }
          // in their state; the initial-load entry has null state. Use that
          // to decide whether a later close can safely ``history.back``.
          popupHashWasPushed = !!(event.state && event.state.popup);
          selectFeature(numericId, { urlMode: 'mark' });
        } else {
          popupHistoryOpen = false;
          popupHashWasPushed = false;
          clearSelectionDom();
        }
      } finally {
        popstateInProgress = false;
      }
    });

    // hashchange fires when the user edits the fragment in the URL bar.
    // (popstate also fires for back/forward — both events fire for that
    // case and the second one is a harmless no-op because selectFeature
    // returns early when numericId === selectedId, and clearSelectionDom
    // is idempotent.)
    window.addEventListener('hashchange', () => {
      const numericId = featureIdFromHash();
      if (numericId !== null) {
        popupHistoryOpen = true;
        // A hashchange adds a real history entry (unlike the initial-load
        // hash, which is part of the entry the user landed on), so a
        // subsequent close can safely pop it.
        popupHashWasPushed = true;
        selectFeature(numericId, { urlMode: 'mark' });
      } else if (location.hash === '' || location.hash === '#') {
        popupHistoryOpen = false;
        popupHashWasPushed = false;
        clearSelectionDom();
      }
    });

    window.addEventListener('keydown', (e) => {
      // Toggle debug mode; ignore when typing in an input/textarea.
      if (e.key === 'd' && !e.target.matches('input, textarea')) {
        DEBUG = !DEBUG;
      }
    });

    // --- Search ---
    //
    // In-memory autocomplete over region names + resort names. All data
    // is already resident after the initial load, so search is purely
    // local — no server round-trip per keystroke, no indexing cost worth
    // worrying about (a few hundred entries total).

    // SNOW-618: the matching, ordering and entry-shaping live in
    // static/js/search_core.js so they can be unit-tested without a
    // MapLibre instance — same *_core.js split scrubber_core.js and
    // basemap_download_core.js use. What stays here is the index itself
    // and everything that touches the DOM or the map.
    const searchCore = self.pwaSearchCore;

    const SEARCH_INDEX = [];

    // Track which regions are already in the index so indexRegion is safe
    // to call multiple times (e.g. from the snowdesk:regions-loaded listener
    // after a country lazy-loads — the CH entries are already present).
    const INDEXED_REGIONS = new Set();

    // SNOW-697: a region contributes its own row plus one per resort, so
    // this pushes a list rather than a single entry. RESORTS_BY_REGION is
    // already populated by the time this first runs (the boot fetch above
    // awaits it) and is not country-scoped, so a country that lazy-loads
    // later finds its resorts waiting. When that fetch failed the map
    // degrades to region-only rows — see its .catch().
    // Resort rows for regions whose country has not loaded yet, by region
    // id, built from the resorts feed (loadUnindexedResorts). A region that
    // loads later replaces its rows with its own, so none is listed twice.
    const UNINDEXED_RESORT_ROWS = new Map();
    const dropUnindexedResortRows = (regionID) => {
      const rows = UNINDEXED_RESORT_ROWS.get(regionID);
      if (!rows) return;
      UNINDEXED_RESORT_ROWS.delete(regionID);
      const drop = new Set(rows);
      const kept = SEARCH_INDEX.filter((entry) => !drop.has(entry));
      SEARCH_INDEX.splice(0, SEARCH_INDEX.length, ...kept);
    };

    const indexRegion = (props) => {
      const regionID = props && props.regionID;
      if (!regionID || INDEXED_REGIONS.has(regionID)) return;
      const entries = searchCore.buildEntries(props, RESORTS_BY_REGION[regionID] || []);
      if (!entries.length) return;
      dropUnindexedResortRows(regionID);
      INDEXED_REGIONS.add(regionID);
      SEARCH_INDEX.push(...entries);
    };

    for (const props of Object.values(REGION_LOOKUP)) {
      indexRegion(props);
    }

    // Extend the index whenever a country's GeoJSON is lazy-loaded.
    document.addEventListener('snowdesk:regions-loaded', (e) => {
      for (const regionID of e.detail.regionIDs) {
        const feature = FEATURE_BY_REGION_ID[regionID];
        if (feature) indexRegion(feature.properties);
      }
    });

    // SNOW-1264: the user's dropped pins, as rows. Not in SEARCH_INDEX,
    // which is built once per region; these come from the favourites feed
    // and change whenever a pin is saved, renamed or removed, so they are
    // rebuilt from it on every read — a handful of rows, no cost worth
    // caching. An unnamed pin is listed on an empty field and never matched
    // by typing (search_core.buildPinEntries).
    const pinEntries = () => searchCore.buildPinEntries(
      favouritesFeedProps || [],
      MAP_STRINGS['search-pin-unnamed'],
    );

    // SNOW-1294: SAC's summits and huts, as rows. Not on map load — the
    // list is read the first time search is focused (loadSummits), so it
    // never adds to first paint, and once: it changes only when an import
    // does. Empty until then, and for good when the read fails with
    // nothing stored, which leaves search as it was before.
    //
    // SNOW-1320: and offline. A read that lands is written through to the
    // overlay cache as `ski_summits` (public, so not partitioned by
    // account), as an area download also writes it; a read that rejects
    // or answers non-OK falls back to that stored list.
    let summitEntries = [];
    /** @type {?Promise<void>} */
    let summitsLoading = null;

    // Only Switzerland's regions load when the map opens, so the index
    // above holds only Swiss resorts until the map goes elsewhere. The
    // resorts feed carries every resort, so the first focus of search adds
    // a row for each one in a region not indexed yet: Méribel or St. Anton
    // is found from Verbier. A failed read is tried again on the next focus.
    /** @type {?Promise<void>} */
    let unindexedResortsLoading = null;
    const loadUnindexedResorts = () => {
      if (!unindexedResortsLoading) {
        unindexedResortsLoading = ensureResortsFeed().then(() => {
          if (!resortsGeojsonCache) {
            unindexedResortsLoading = null;
            return;
          }
          const rows = searchCore.buildUnindexedResortEntries(
            resortsGeojsonCache.features,
            { has: (regionID) => INDEXED_REGIONS.has(regionID) || UNINDEXED_RESORT_ROWS.has(regionID) },
          );
          for (const [regionID, entries] of Object.entries(rows)) {
            UNINDEXED_RESORT_ROWS.set(regionID, entries);
            SEARCH_INDEX.push(...entries);
          }
          if (inputEl.value && document.activeElement === inputEl) showMatches();
        });
      }
      return unindexedResortsLoading;
    };

    // SNOW-1608: the listed places, as rows (search_core.buildPlaceEntries),
    // read from /api/places.json the first time search is focused, as the
    // summits are. Empty until then, and when the read fails.
    /** @type {?Promise<void>} */
    let placesLoading = null;
    let placesLoaded = false;
    const loadPlaces = () => {
      if (!PLACES_URL) return Promise.resolve();
      if (!placesLoading) {
        placesLoading = fetch(PLACES_URL, { credentials: 'same-origin' })
          .then((resp) => (resp.ok ? resp.json() : null))
          .then((body) => {
            placesLoaded = true;
            placeEntries.splice(0, placeEntries.length, ...searchCore.buildPlaceEntries(
              (body && body.places) || [],
              MAP_STRINGS['search-type-place'],
            ));
          })
          .catch(() => {
            // A failed read is tried again on the next focus.
            placesLoading = null;
          });
      }
      return placesLoading;
    };
    // A stored row of any other shape is read as nothing stored.
    const storedSummits = async () => {
      const row = await window.pwaMapOverlayCache?.getOverlay('ski_summits');
      return row && Array.isArray(row.summits) ? row : null;
    };
    const loadSummits = () => {
      if (!SKI_SUMMITS_URL) return Promise.resolve();
      if (!summitsLoading) {
        summitsLoading = fetch(SKI_SUMMITS_URL, { credentials: 'same-origin' })
          .then((resp) => (resp.ok ? resp.json() : null))
          .then(
            (body) => {
              if (body && Array.isArray(body.summits)) {
                window.pwaMapOverlayCache?.putOverlay('ski_summits', body);
                return body;
              }
              return storedSummits();
            },
            () => storedSummits(),
          )
          .then((body) => {
            summitEntries = searchCore.buildSummitEntries(
              (body && body.summits) || [],
              {
                summit: MAP_STRINGS['search-type-summit'],
                hut: MAP_STRINGS['search-type-hut'],
                altitude: MAP_STRINGS['search-summit-altitude'],
                'tours-one': MAP_STRINGS['search-summit-tours-one'],
                'tours-other': MAP_STRINGS['search-summit-tours-other'],
              },
              document.documentElement.lang || undefined,
            );
          })
          .catch(() => {});
      }
      return summitsLoading;
    };

    const runSearch = (query) => searchCore.runSearch(
      SEARCH_INDEX.concat(pinEntries(), placeEntries, summitEntries),
      query,
    );

    const inputEl = document.getElementById('search-input');
    const resultsEl = document.getElementById('search-results');
    const pillEl = document.getElementById('search-pill');
    const toggleEl = document.getElementById('search-toggle');
    // SNOW-1173: on a desktop the region chip is folded into search — this
    // label names the selection at rest (map_region_panel.js fills it) and
    // a press opens search, as the toggle does. map.css hides it on a phone.
    const regionLabelEl = document.getElementById('search-region-label');
    let currentResults = [];
    let activeIdx = -1;
    // False while the list is the pinned regions rather than matches.
    let previewTop = true;
    // SNOW-188: The map feature id currently highlighted as a search
    // preview (keyboard/pointer hover over a search result). Carried via
    // its own ``previewing`` feature-state so it stacks independently of
    // the click-driven ``selected`` state and clears cleanly when the
    // dropdown closes — no popup, just the highlight.
    let previewedFeatureId = null;

    const setPreview = (regionID) => {
      const nextId = regionID ? FEATURE_BY_REGION_ID[regionID]?.id : null;
      if (nextId === previewedFeatureId) return;
      if (previewedFeatureId !== null) {
        setRegionEmphasis(map, previewedFeatureId, { previewing: false });
      }
      previewedFeatureId = nextId ?? null;
      if (previewedFeatureId !== null) {
        setRegionEmphasis(map, previewedFeatureId, { previewing: true });
      }
      // regions-line-selected paints line-opacity from feature-state,
      // which doesn't trigger an automatic redraw — match the
      // selectFeature path and nudge MapLibre into repainting now.
      map.triggerRepaint();
    };

    // Pill expansion — the collapsed default shows only the icon toggle.
    // Tapping it switches the pill into the expanded state, which reveals
    // the input (CSS transition) and moves focus. The pill stays expanded
    // as long as the user is interacting with it; Escape or an outside
    // pointerdown collapses it back (see handlers below).
    // SEARCH IS WHERE THE PINNED REGIONS ARE (Hugo, 16 Oct, for the phone;
    // SNOW-1173 for every width). They lived in the region chip's dropdown
    // panel until that panel was retired, so an empty field lists them, and
    // typing replaces them with matches. The rows come from
    // map_region_panel.js's loaded list (window.pwaPinnedRegions) — one
    // loader for the list, the pin roundel and this. A visitor has none, and
    // sees nothing until they type.

    //
    // The favourited resorts join them, above, under "Pinned resorts" (Hugo,
    // 25 Oct): a starred resort is a Favourite, listed in the Favourites
    // panel as a place on the map, and listed here as somewhere to go —
    // the same row a typed match draws, opening the same resort. Their rows
    // come from the favourites feed (favouritesFeedProps), which the layer
    // loads at boot; with the layer switched off the boot read for the saved
    // resorts' dots (SNOW-1504) or the first empty-field focus reads it
    // (loadFavouritesFeed), once.

    const pinnedResults = () => {
      const ids = window.pwaPinnedRegions?.ids?.() || [];
      return ids
        .map((id) => SEARCH_INDEX.find((e) => e.type === 'region' && e.regionID === id))
        .filter(Boolean);
    };

    const pinnedResortResults = () => searchCore.buildPinnedResortEntries(favouritesFeedProps || []);

    // SNOW-1264: dropped pins join the empty field, under "Pinned places"
    // (Hugo, 28 Oct: a favourite is a shortcut to somewhere on the map),
    // below the pinned resorts since 3 Dec (Hugo: "Resorts should be at the
    // top"), and over the pinned regions.
    // SNOW-1229 had declined listing them here because typing could not
    // find one; a named pin is now matched by its name too.

    // SNOW-1231: while the "Find a resort" walkthrough runs
    // (map_resort_guide.js) the empty field leads with its words and a few
    // popular resorts, above the visitor's own pins. The rows are the
    // pinned-resort shape, slug and all, so a pick opens the resort exactly
    // as a pinned one does. 'snowdesk:search-suggestions' with no resorts
    // takes them away again.
    /** @type {?{heading: string, items: Array<Object>, lead: ?Element}} */
    let suggestions = null;
    document.addEventListener('snowdesk:search-suggestions', (ev) => {
      const detail = ev.detail || {};
      const resorts = Array.isArray(detail.resorts) ? detail.resorts : [];
      suggestions = resorts.length
        ? {
          heading: detail.heading || '',
          items: searchCore.buildPinnedResortEntries(resorts.map((r) => ({
            resort_slug: r.slug,
            resort_name: r.name,
            resort_region_id: r.region_id,
            resort_region_name: r.region_name,
          }))).sort((a, b) => resorts.findIndex((r) => r.slug === a.slug)
            - resorts.findIndex((r) => r.slug === b.slug)),
          lead: detail.lead instanceof Element ? detail.lead : null,
        }
        : null;
      if (!inputEl.value && !resultsEl.hidden) showEmptyState();
    });

    /** The empty field's headed groups, any possibly absent. */
    const pinnedGroups = () => {
      const pinnedResorts = pinnedResortResults();
      // A popular resort the visitor has pinned is listed once, as theirs.
      const popular = suggestions
        ? suggestions.items.filter((r) => !pinnedResorts.some((p) => p.slug === r.slug))
        : [];
      return [
        { heading: suggestions ? suggestions.heading : '', items: popular },
        { heading: MAP_STRINGS['search-group-pinned-resorts'], items: pinnedResorts },
        { heading: MAP_STRINGS['search-group-pinned-places'], items: pinEntries() },
        { heading: MAP_STRINGS['search-group-pinned'], items: pinnedResults() },
      ];
    };

    const showEmptyState = () => {
      previewTop = false;
      renderPinned(pinnedGroups());
      // Either list may still be loading on a first focus straight after
      // boot; redraw once both have settled.
      Promise.all([
        window.pwaPinnedRegions?.ready?.() || Promise.resolve(),
        loadFavouritesFeed(),
      ]).then(() => {
        if (!inputEl.value && document.activeElement === inputEl) {
          previewTop = false;
          renderPinned(pinnedGroups());
        }
      });
    };

    /** Matches for a typed query, the top one previewed on the map. */
    const showMatches = () => {
      previewTop = true;
      renderResults(runSearch(inputEl.value));
      // A named pin is a match too (SNOW-1264), and the feed holding it may
      // not have been read yet on a first typed query; redraw once it has.
      if (favouritesFeedProps === null) {
        loadFavouritesFeed().then(() => {
          if (inputEl.value && document.activeElement === inputEl) {
            renderResults(runSearch(inputEl.value));
          }
        });
      }
      // So are the places (SNOW-1608), read on the first focus too.
      if (PLACES_URL && !placesLoaded) {
        loadPlaces().then(() => {
          if (inputEl.value && document.activeElement === inputEl) {
            renderResults(runSearch(inputEl.value));
          }
        });
      }
      // So are the summits (SNOW-1294), read on the first focus; a query
      // typed before they arrive is answered again when they do.
      if (SKI_SUMMITS_URL && !summitEntries.length) {
        loadSummits().then(() => {
          if (inputEl.value && document.activeElement === inputEl) {
            renderResults(runSearch(inputEl.value));
          }
        });
      }
    };

    const openSearch = () => {
      pillEl.setAttribute('data-state', 'expanded');
      toggleEl.setAttribute('aria-expanded', 'true');
      // Defer focus one frame so the width transition starts before the
      // caret appears — avoids a flash of the input at width 0.
      window.requestAnimationFrame(() => inputEl.focus());
      loadSummits();
      loadPlaces();
      loadUnindexedResorts();
      if (inputEl.value) showMatches();
      else showEmptyState();
    };

    const collapseSearch = () => {
      pillEl.setAttribute('data-state', 'collapsed');
      toggleEl.setAttribute('aria-expanded', 'false');
      closeResults();
      inputEl.blur();
    };

    toggleEl.addEventListener('click', (e) => {
      // When already expanded, the toggle is just the leading icon of a
      // live search input — swallow the click so users don't accidentally
      // collapse mid-query. Escape or an outside pointerdown is the
      // deliberate collapse path.
      if (pillEl.getAttribute('data-state') === 'expanded') return;
      e.preventDefault();
      openSearch();
    });

    regionLabelEl?.addEventListener('click', (e) => {
      e.preventDefault();
      openSearch();
    });

    const closeResults = () => {
      resultsEl.hidden = true;
      inputEl.setAttribute('aria-expanded', 'false');
      inputEl.removeAttribute('aria-activedescendant');
      activeIdx = -1;
      setPreview(null);
    };

    const setActive = (idx) => {
      // Rows only: the group headings are not options (renderResults).
      const items = resultsEl.querySelectorAll('.search-result');
      if (activeIdx >= 0 && items[activeIdx]) items[activeIdx].classList.remove('active');
      activeIdx = idx;
      if (idx >= 0 && items[idx]) {
        items[idx].classList.add('active');
        inputEl.setAttribute('aria-activedescendant', items[idx].id);
        items[idx].scrollIntoView({ block: 'nearest' });
      } else {
        inputEl.removeAttribute('aria-activedescendant');
      }
      // Mirror the active row on the map as a preview highlight — same
      // visual as a click selection but without opening the popup.
      // When idx === -1 (Enter not pressed yet, ArrowUp past the top),
      // preview the first result so the highlight tracks what Enter
      // would pick.
      // The pinned list (an empty field) previews nothing until
      // a row is arrowed to: nothing has been asked for yet, and an outline
      // on the first pinned region read as a second selection.
      const previewItem = currentResults[idx >= 0 ? idx : (previewTop ? 0 : -1)];
      // A pin row previews nothing (SNOW-1264): it goes to a point, not to
      // the region it happens to sit in. Nor does a summit (SNOW-1294).
      // Nor does a place (SNOW-1608).
      const pointRow = previewItem
        && (previewItem.type === 'pin' || previewItem.type === 'summit' || previewItem.type === 'place');
      setPreview(previewItem && !pointRow ? previewItem.regionID : null);
    };

    // The day's level as a .danger-tile digit, keyed as the feature-state
    // `rating` the choropleth paints from.

    // SNOW-1177: the resort glyph the embed renders from _icon_resort.html.
    const resortIconTemplate = /** @type {HTMLTemplateElement|null} */ (
      document.getElementById('search-resort-icon-template')
    );
    // SNOW-1366: a region's map glyph, from the partial the place rows use.
    const regionIconTemplate = /** @type {HTMLTemplateElement|null} */ (
      document.getElementById('search-region-icon-template')
    );
    // SNOW-1264: a dropped pin's glyph — the Places placemark since
    // SNOW-1521, from the partial the Places tab uses.
    const pinIconTemplate = /** @type {HTMLTemplateElement|null} */ (
      document.getElementById('search-pin-icon-template')
    );
    // SNOW-1608: a listed place's glyph, the village house.
    const placeIconTemplate = /** @type {HTMLTemplateElement|null} */ (
      document.getElementById('search-place-icon-template')
    );

    /**
     * The leading tile of a result row (SNOW-1173). The shapes and glyphs
     * live in static/js/search_result_tile_core.js (SNOW-1521), so a test
     * can reach them; this passes it the embed's glyph templates.
     *
     * @param {{type: string, regionID: string, hut?: boolean}} r The row.
     * @returns {Element} The tile, decorative (aria-hidden).
     */
    const resultTile = (r) => self.pwaSearchResultTileCore.resultTile(r, {
      resort: resortIconTemplate,
      region: regionIconTemplate,
      pin: pinIconTemplate,
      place: placeIconTemplate,
    });

    /**
     * Render the dropdown: the rows under one heading per kind.
     *
     * SNOW-1173: resort and region rows had the same shape — a name, a line
     * under it and the region's code — so the first rows for "verb" were
     * four resorts reading as regions, each with a code that names a
     * bulletin rather than a resort (Hugo, 21 Oct). They are now grouped
     * (search_core's groupResults: the kind holding the best match leads)
     * and drawn differently: a resort row has the pin tile and "in
     * <region>" and no badge; a region row has its danger tile and keeps
     * the flag and code. An empty field passes `pinned` — its own groups,
     * "Pinned resorts" over "Pinned regions" (renderPinned) — with the
     * selected region marked.
     *
     * Headings are role="presentation" items outside the option sequence:
     * the keyboard and aria-activedescendant walk `.search-result` rows
     * only, so `currentResults[i]` is still the i-th row.
     *
     * @param {Array<Object>} results Ranked rows.
     * @param {Array<{heading: string, items: Array<Object>}>} [pinned] The
     *   empty field's headed groups, in place of the per-kind ones; their
     *   rows are `results`, in order.
     * @returns {void}
     */
    const renderResults = (results, pinned) => {
      resultsEl.replaceChildren();
      activeIdx = -1;
      if (results.length === 0) {
        currentResults = results;
        closeResults();
        return;
      }
      const GROUP_HEADINGS = {
        pin: MAP_STRINGS['search-group-pinned-places'],
        resort: MAP_STRINGS['search-group-resorts'],
        place: MAP_STRINGS['search-group-places'],
        region: MAP_STRINGS['search-group-regions'],
        summit: MAP_STRINGS['search-group-summits'],
      };
      const groups = pinned
        ? pinned.map((g) => ({ heading: g.heading, items: g.items }))
        : searchCore.groupResults(results).map((g) => ({
          heading: GROUP_HEADINGS[g.type] || '',
          items: g.items,
        }));
      // The rows in the order they are drawn, which is the order the
      // keyboard walks — grouping can move a row from where it ranked.
      currentResults = groups.flatMap((g) => g.items);
      let i = 0;
      groups.forEach((group) => {
        const head = document.createElement('li');
        head.className = 'search-group-heading';
        head.setAttribute('role', 'presentation');
        head.textContent = group.heading;
        resultsEl.append(head);
        group.items.forEach((r) => {
          const li = document.createElement('li');
          li.className = 'search-result';
          li.setAttribute('role', 'option');
          li.id = `search-result-${i}`;
          i += 1;
          li.dataset.resultType = r.type;
          // A region row only: a pinned resort shares its region's id, and
          // is not the selection when its region is.
          if (pinned && r.type === 'region' && selectedId !== null
            && FEATURE_BY_REGION_ID[r.regionID]?.id === selectedId) {
            li.classList.add('is-current');
            li.setAttribute('aria-current', 'true');
          }

          const text = document.createElement('div');
          text.className = 'search-result-text';
          const primary = document.createElement('div');
          primary.className = 'search-result-primary';
          const typeLabel = document.createElement('span');
          typeLabel.className = 'search-result-type';
          // Trailing space inside the hidden span, not a text node between
          // the two: the span is clipped to a 1px box, so a separator
          // outside it can collapse and leave a screen reader reading
          // "ResortVerbier" as one word. Invisible either way.
          const TYPE_LABELS = {
            pin: MAP_STRINGS['search-type-pin'],
            resort: MAP_STRINGS['search-type-resort'],
            region: MAP_STRINGS['search-type-region'],
            place: MAP_STRINGS['search-type-place'],
          };
          const typeWord = r.type === 'summit'
            ? MAP_STRINGS[r.hut ? 'search-type-hut' : 'search-type-summit']
            : TYPE_LABELS[r.type];
          typeLabel.textContent = (typeWord || '') + ' ';
          primary.append(typeLabel, document.createTextNode(r.primary));

          const secondary = document.createElement('div');
          secondary.className = 'search-result-secondary';
          // Region row: the parent L2 sub-region name, blank where the
          // fixture has no descriptive L2 (AT/IT). Resort row: "in" the
          // region it belongs to, so resorts sharing a first word stay told
          // apart and the region it opens on is named in words.
          // A pin row: "in" the region it was dropped in, or nothing for a
          // pin outside every region (SNOW-1264).
          // A summit row's line is already its own words (SNOW-1294).
          const placed = r.type === 'resort' || r.type === 'pin';
          secondary.textContent = placed && r.secondary
            ? self.pwaStrings.interpolate(MAP_STRINGS['search-resort-in'], { region: r.secondary })
            : r.secondary;
          // SNOW-1608: a place row says what it is and where — "Village ·
          // in Val de Bagnes", the region named from the map's own regions.
          if (r.type === 'place' && r.regionID) {
            const regionName = FEATURE_BY_REGION_ID[r.regionID]?.properties?.name || r.regionID;
            secondary.textContent = [
              r.secondary,
              self.pwaStrings.interpolate(MAP_STRINGS['search-resort-in'], { region: regionName }),
            ].filter(Boolean).join(' · ');
          }
          text.append(primary, secondary);
          li.append(resultTile(r), text);

          // The flag and code name a bulletin region, so only a region row
          // carries them (SNOW-1173). SNOW-188: the country is the
          // ISO-3166 alpha-2 prefix of the EAWS id (CH-4115 → ch). Only the
          // four countries with flag symbols in the map.html sprite render
          // a flag; an unknown prefix falls back to the bare id rather than
          // a broken <use>.
          if (r.type === 'region') {
            const badge = document.createElement('span');
            badge.className = 'search-result-badge';
            const country = (r.regionID.split('-')[0] || '').toLowerCase();
            if (['ch', 'at', 'fr', 'it'].includes(country)) {
              const flag = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
              flag.setAttribute('class', `search-result-flag search-result-flag--${country}`);
              flag.setAttribute('aria-hidden', 'true');
              const use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
              use.setAttribute('href', `#flag-${country}`);
              flag.append(use);
              badge.append(flag);
            }
            badge.append(document.createTextNode(r.regionID));
            li.append(badge);
          }
          // pointerdown only holds the input's focus (preventDefault), and
          // the pick happens on click. Picking on pointerdown hid the list
          // before the tap ended, so the rest of the tap landed on the map
          // under it and selected whichever region was there (Hugo, 16
          // Oct). Nothing closes the list on blur, and the
          // outside-pointerdown handler below ignores the list, so the row
          // is still there when its click fires.
          li.addEventListener('pointerdown', (e) => {
            e.preventDefault();
          });
          li.addEventListener('click', (e) => {
            e.preventDefault();
            chooseResult(r);
          });
          resultsEl.append(li);
        });
      });
      resultsEl.hidden = false;
      inputEl.setAttribute('aria-expanded', 'true');
      // Preview the top match before any arrow-key press so the highlight
      // tracks what Enter would pick. setActive(-1) keeps activeIdx
      // unanchored (so ArrowDown still lands on row 0) but routes the
      // first result through setPreview.
      setActive(-1);
    };

    /**
     * Render the empty field's groups, dropping an empty one.
     *
     * @param {Array<{heading: string, items: Array<Object>}>} groups
     * @returns {void}
     */
    const renderPinned = (groups) => {
      const shown = groups.filter((g) => g.items.length);
      renderResults(shown.flatMap((g) => g.items), shown);
      // The walkthrough's words lead the list (SNOW-1231). A copy, so the
      // original stays where its module keeps it; its buttons are handled
      // by delegation, which a copy keeps.
      if (suggestions && suggestions.lead && !resultsEl.hidden) {
        const li = document.createElement('li');
        li.className = 'search-resort-guide-lead';
        li.setAttribute('role', 'presentation');
        li.append(suggestions.lead.cloneNode(true));
        resultsEl.prepend(li);
      }
    };

    const chooseResult = (item) => {
      // SNOW-1294: a summit row takes the map to the summit, with the
      // ski-touring layer on if it was off (ski_tours.js openSummit); the
      // reader then taps a tour's line (SNOW-1306).
      if (item.type === 'summit') {
        inputEl.value = '';
        collapseSearch();
        window.pwaSkiTours?.openSummit?.({ key: item.key, lon: item.lon, lat: item.lat });
        return;
      }
      // SNOW-1608: a place row flies to the place, marks it and opens its
      // sheet.
      if (item.type === 'place') {
        inputEl.value = '';
        collapseSearch();
        openPlace({ shortId: item.shortId, name: item.primary, lngLat: [item.lon, item.lat] });
        return;
      }
      // SNOW-1264: a pin row goes to the pin and opens what a tap on it
      // opens — the same path as the ?favourite= deep link.
      if (item.type === 'pin') {
        inputEl.value = '';
        collapseSearch();
        showFavourite(item.uuid);
        return;
      }
      // SNOW-1161: a resort row opens the resort — its pin and its sheet —
      // rather than its parent region, which is what a resort tapped on the
      // map does. A resort the pin feed does not carry (no coordinates yet)
      // falls through to its region, the row's own badge.
      if (item.type === 'resort') {
        inputEl.value = '';
        collapseSearch();
        // A pinned resort row knows its slug (search_core's
        // buildPinnedResortEntries); a typed match knows only its name.
        const matches = item.slug
          ? (props) => props.id === item.slug
          : (props) => props.name === item.primary && (!props.region_id || props.region_id === item.regionID);
        openResort(matches, () => chooseRegion(item));
        return;
      }
      chooseRegion(item);
    };

    const chooseRegion = (item) => {
      const feature = FEATURE_BY_REGION_ID[item.regionID];
      if (!feature) return;
      // The field empties again: the region sheet names the pick, and an
      // empty field is what lists the pinned regions next time.
      inputEl.value = '';
      collapseSearch();
      // Moves the selection (highlight + ribbon + readout + hash). Picking the
      // region that is already selected changes nothing — the deselect
      // toggle is a map gesture only, so a search pick never clears the
      // selection — but it reopens that region's sheet if it was closed
      // (SNOW-1173: on a desktop search is where the chip that did this went).
      if (feature.id === selectedId) window.pwaRegionSheet?.reopen?.();
      selectFeature(feature.id);
      // The pinned regions moved here from the chip's panel, whose rows
      // framed what they selected (row_focus.js's rule); a pick from search
      // does the same, so the region lands beside the sheet it opens rather
      // than wherever the map happened to be.
      window.pwaMapFocus?.region?.(item.regionID);
    };

    inputEl.addEventListener('input', () => {
      if (inputEl.value) showMatches();
      else showEmptyState();
    });

    inputEl.addEventListener('focus', () => {
      // On a phone the input is always showing, so a tap lands here without
      // passing through the toggle; mark the pill open all the same.
      if (pillEl.getAttribute('data-state') !== 'expanded') {
        pillEl.setAttribute('data-state', 'expanded');
        toggleEl.setAttribute('aria-expanded', 'true');
      }
      loadSummits();
      loadPlaces();
      loadUnindexedResorts();
      if (inputEl.value) showMatches();
      else showEmptyState();
    });

    inputEl.addEventListener('keydown', (e) => {
      if (e.key === 'ArrowDown') {
        if (!currentResults.length) return;
        e.preventDefault();
        setActive(Math.min(activeIdx + 1, currentResults.length - 1));
      } else if (e.key === 'ArrowUp') {
        if (!currentResults.length) return;
        e.preventDefault();
        // Allow ArrowUp past index 0 back to -1, returning focus to the
        // free-typed state (ARIA APG combobox pattern — keyboard users
        // must not get trapped inside the list).
        setActive(Math.max(activeIdx - 1, -1));
      } else if (e.key === 'Enter') {
        const pick = activeIdx >= 0 ? currentResults[activeIdx] : currentResults[0];
        if (pick) {
          e.preventDefault();
          chooseResult(pick);
        }
      } else if (e.key === 'Escape') {
        if (inputEl.value) {
          inputEl.value = '';
          showEmptyState();
        } else {
          collapseSearch();
        }
      }
    });

    // Collapse the pill and close the dropdown on outside pointer
    // interaction. Use pointerdown (before focus changes) and ignore
    // clicks inside the pill itself or the results list so li and
    // toggle handlers still fire.
    document.addEventListener('pointerdown', (e) => {
      if (pillEl.contains(e.target)) return;
      if (resultsEl.contains(e.target)) return;
      collapseSearch();
    });

    // ---- Initial-load hash → region focus (SNOW-39) ----
    //
    // If the user landed on ``/map/#CH-xxxx``, open the popup for that
    // region. ``urlMode: 'mark'`` because the URL already matches —
    // selectFeature just needs to record that our hash is the active
    // history entry. Unknown / malformed hashes are silently ignored.
    //
    // SNOW-1625: and framed, through ``openRegion``, which also holds a
    // region outside Switzerland until its country's regions arrive. The
    // Today cards' "Open <place> on the map" is such a link.
    const initialHashRegion = location.hash.slice(1);
    if (REGION_ID_RE.test(initialHashRegion)) {
      openRegion(initialHashRegion, { urlMode: 'mark' });
    }

    // SNOW-58: re-install our source + layers when a new basemap style
    // finishes loading. ``style.load`` only fires reliably for the
    // initial style; ``setStyle()`` doesn't always re-emit it (known
    // quirk in MapLibre 4.x). ``styledata`` is the dependable signal —
    // it fires multiple times during setStyle, so the install function
    // is idempotent (early-returns when the source is already present)
    // and we gate the rest on whether the source needs re-adding.
    //
    // setStyle wipes all sources, layers, and feature-state added on
    // top of the previous style. Layer-bound event handlers (the
    // dblclick wire above) survive because they're
    // bound by layer id — re-adding a layer with the same id revives
    // them. Feature-state does not survive: we restore the selection
    // outline here, and the whole choropleth via repaintAfterStyleSwap.

    /**
     * Repaint every region's rating after a style swap dropped the source.
     *
     * Reinstalling the 'regions' source wipes feature-state, and rating IS
     * feature-state — so without this the entire choropleth falls through
     * the paint expression's `match` to `no_rating` grey and the map goes
     * blank the moment the user picks a different basemap.
     *
     * The date this reads used to be `readUrlDateParam()` alone, which was
     * null whenever the map was showing a date the scrubber had committed
     * silently — the ordinary way to arrive on the page back then — so the
     * bug this fixes was not an edge case, it was every visitor who had not
     * deep-linked to a date and then changed basemap.
     *
     * The precedence between the committed date and `?d=` lives in
     * `choropleth_core.js` so it can be unit-tested; this function is the
     * MapLibre wiring around it.
     *
     * SNOW-660: null now means what it says — no day has been asked for —
     * and the answer is to paint NOTHING. The swap has already wiped
     * feature-state, so returning here leaves a genuinely uncoloured map,
     * which is the same map the visitor was looking at before they changed
     * basemap. The boot frame survives only as the offline fallback below,
     * where it is the requested day's frame and so cannot invent a day.
     */
    const repaintAfterStyleSwap = () => {
      const dateKey = self.pwaChoroplethCore.repaintDateForStyleSwap(
        currentDisplayedDate, readDisplayDate(),
      );
      if (!dateKey) return;
      getSeasonRatings()
        .then((ratings) => repaintRegionsForDate(dateKey, ratings))
        .catch(() => {
          // Offline or a failed feed — the boot frame is the best colours
          // available for the day that WAS asked for, and is strictly better
          // than leaving the map grey.
          paintBootRatings();
        });
    };

    map.on('styledata', () => {
      if (!geojsonCache) return;          // initial load — handled above
      // Gate on the fill LAYER, not just the source: a setStyle that leaves
      // the 'regions' source behind while dropping its layers (see
      // installRegionsLayers) would otherwise satisfy a source-only guard
      // and skip the whole reinstall, stranding the overlay.
      if (map.getSource('regions') && map.getLayer('regions-fill')) return;

      // SNOW-473: overlayState is seeded once at boot and never updated by the
      // picker (which writes localStorage + the live layer only), so re-seeding
      // layer visibility from it after a basemap swap would revert every tier to
      // its boot value. Re-sync from the localStorage shadow (the source of truth
      // the picker keeps current) before any install fn reads overlayState.
      // Mirrors the boot-seed near line 350 — keep the two in sync when adding
      // an overlay key. 'downloaded' is deliberately absent (SNOW-645
      // review — see overlayState's own declaration): it is not a key of
      // overlayState any more, and installRegionsLayers reads
      // downloadedOverlayVisible instead, which this handler must not touch
      // — a basemap swap must not silently close the downloads overlay out
      // from under an open "Manage downloads" sheet.
      for (const key of ['weather', 'terrain_filter', 'unsupported']) {
        overlayState[key] = readBoolStorage(OVERLAY_STORAGE_KEY[key], false);
      }
      overlayState.routes = readBoolStorage(OVERLAY_STORAGE_KEY.routes, true);
      overlayState.your_season =
        !!TRIP_LINES_URL && readBoolStorage(OVERLAY_STORAGE_KEY.your_season, true);
      overlayState.problem_terrain =
        PROBLEM_TERRAIN_ENABLED && readBoolStorage(OVERLAY_STORAGE_KEY.problem_terrain, true);
      overlayState.community_reports = readBoolStorage(OVERLAY_STORAGE_KEY.community_reports, true);
      overlayState.ski_tours = readSkiTouringPart('ski_tours');
      overlayState.ski_summits = readSkiTouringPart('ski_summits');
      overlayState.rest_zones = SKI_ROUTES_ELIGIBLE && readBoolStorage(OVERLAY_STORAGE_KEY.rest_zones, false);
      // l1, l2, l4 and bulletins are re-seeded before any install fn runs: the
      // fill's layout is derived from l4 and bulletins, and the bulletin
      // boundary's visibility from bulletins alone rather than a key of its
      // own.
      //
      // SNOW-872: the same configured defaults the boot seed used, read
      // through the same one owner. A literal left here would mean the
      // opening view held until the visitor changed basemap and then quietly
      // reverted to the shipped one — which is the failure mode this block's
      // duplication has always risked.
      for (const key of ['l1', 'l2', 'l4']) {
        overlayState[key] = readBoolStorage(
          OVERLAY_STORAGE_KEY[key], MAP_DEFAULTS.boundary === key,
        );
      }
      // SNOW-656: ``setPreference``, not ``choose`` — a basemap swap is not a
      // click, and must leave the downloads suppression (and the downloads
      // overlay itself, per the note above) exactly as it found them.
      overlayState.bulletins = BULLETINS_CORE.seedFromLegacy(
        readStorage(OVERLAY_STORAGE_KEY.bulletins),
        readStorage(OVERLAY_STORAGE_KEY.l4),
        MAP_DEFAULTS.opacityStep,
      );
      bulletinsVisibility = BULLETINS_CORE.setPreference(
        bulletinsVisibility, overlayState.bulletins,
      );
      overlayState.favourites = readFavouritesPreference();

      // SNOW-478: the new basemap has its own glyph server and fonts, so
      // re-derive the overlay label font before re-installing any layer.
      overlayTextFont = deriveOverlayTextFont();

      // setStyle wipes every source and layer we added, including the
      // merged multi-country caches. The per-install BASE_LAYER_FILTERS
      // snapshot is also stale (it referenced layers that no longer exist).
      // Re-install with whatever is currently in the caches, then clear
      // loadedCountries (except CH, which is always present in geojsonCache)
      // and re-fetch any country that was active but whose data lived only
      // in the old merged source. Without this, re-toggling a country that
      // was loaded before the basemap switch is a no-op (loadedCountries
      // still has the code), so the data never comes back.
      installRegionsLayers(geojsonCache);
      // SNOW-978: the terrain filter went with the style too. Re-added
      // after the regions here rather than before them — it resolves its
      // own `beforeId` against 'regions-fill', so it slots underneath either
      // way and neither call site has to know the other's order.
      installTerrainFilterLayer();
      // SNOW-979: the problem-terrain layer now; the painted regions'
      // feature state went with the regions source, and a state written
      // before the new source has loaded is dropped, so that waits for idle.
      installBulletinTerrainLayer();
      if (BULLETIN_TERRAIN_ELIGIBLE) map.once('idle', () => syncBulletinTerrainFill(true));
      // SNOW-59: overlays got wiped with the rest of the style. Re-add
      // them and let the install function re-apply the persisted
      // visibility from overlayState.
      installOverlayLayers(majorGeojsonCache, subGeojsonCache);
      // SNOW-78: same story for the resorts pin layer.
      installResortsLayer(resortsGeojsonCache);
      // SNOW-323: Re-install the bulletin-groupings layer if L3 was enabled
      // before the basemap swap. Seed it with the last-drawn FC (no refetch);
      // if it was mid-scrub and blanked, seed empty and let the next settle
      // redraw.
      if (overlayLoaded.l3) {
        installBulletinGroupingsLayer(
          groupingsDrawn ? currentGroupingsFC : EMPTY_FEATURE_COLLECTION,
        );
      }
      // SNOW-419: re-install the community-reports layer if it was enabled
      // before the basemap swap, seeded from the last-fetched cache (no
      // refetch).
      if (overlayLoaded.community_reports) {
        installCommunityReportsLayer(communityReportsGeojsonCache);
      }
      // SNOW-493 finding 2: favourites was never re-installed here, so a
      // basemap swap silently dropped every favourite pin even though
      // favouritesGeojsonCache still held the data (fetched once, never
      // re-requested). Re-install it whenever it was loaded before the
      // swap, mirroring the community-reports reinstall above.
      if (overlayLoaded.favourites) {
        installFavouritesLayer(favouritesGeojsonCache);
      }
      // SNOW-761: the weather symbols went with the style too, along with
      // every registered icon image. installWeatherLayer re-registers them
      // from the module-level decode cache, so this costs no network.
      if (overlayLoaded.weather) {
        installWeatherLayer(weatherGeojsonCache);
      }
      // SNOW-687: same story for the route lines — re-install from the
      // last-fetched cache rather than re-requesting an endpoint whose
      // answer has not changed (and which a basemap swap made offline
      // cannot reach at all).
      if (overlayLoaded.routes) {
        installRoutesLayer(routesGeojsonCache);
      }
      // SNOW-1742: and the trip lines for Your season, from the same cache,
      // with Routes off as with it on (installTripLines is idempotent).
      if (overlayLoaded.your_season) {
        installTripLines();
        raiseMarkerLayers();
      }
      // SNOW-828: the trip's line went with the style too. Gated on the
      // cache alone and not on an ``overlayLoaded`` key, because a trip is
      // not an overlay — the cache is null for every visit that did not
      // arrive on a trip link, which is what makes this a no-op for almost
      // everyone. Re-installed from the cache rather than re-fetched: the
      // parameter naming the trip was stripped on arrival, so there is no
      // longer anything in the URL to fetch it from.
      if (tripRouteGeojsonCache) {
        installTripRouteLayers(tripRouteGeojsonCache);
      }
      // SNOW-1278: and the open tour's.
      paintTourRoute();

      // SNOW-172 / SNOW-493 finding 3: re-apply country filters for the
      // freshly-installed layers. geojsonCache/majorGeojsonCache/
      // subGeojsonCache already hold every merged country's features —
      // installRegionsLayers/installOverlayLayers above installed that
      // complete merged data as-is — so no re-fetch is needed here.
      // Previously this block cleared ``loadedCountries`` down to just
      // ``ch`` and called ``ensureCountryLoaded`` again for every
      // currently-enabled country, which re-fetched and re-merged data the
      // caches already contained, duplicating every foreign region's
      // features on each basemap swap. ``loadedCountries`` itself is
      // untouched by ``setStyle`` (it isn't reset elsewhere), so it still
      // accurately reflects what's already merged into the caches above —
      // nothing further to load.
      applyCountryFilters();

      // SNOW-658: the four roundels' "my overlay is on the map" state has to
      // be repainted here or a basemap swap leaves it stating the pre-swap
      // answer for the rest of the session — the path a boot-only
      // implementation passes without.
      //
      // SNOW-658 review: announced AFTER the re-installs above, not beside
      // the overlayState re-seed at the top of this handler. setStyle has
      // torn every app layer off the map by then, so a ring painted at that
      // point would read the empty style and report "not shown" for an
      // overlay that is about to be re-installed a few lines later — now
      // that the bridges answer from paint rather than from the preference
      // this handler had just re-read.
      announceOverlayVisibility();

      if (selectedId !== null) {
        setRegionEmphasis(map, selectedId, { selected: true });
      }
      repaintAfterStyleSwap();

      // A new basemap style has just loaded and its overlays are back.
      // Notify per-basemap consumers (the region-download icon re-probes its
      // done-state against the new basemap's tile template; anything else
      // that cares about "which basemap am I on now") — the reinstall body
      // only runs on a genuine style change, so this fires once per swap.
      document.dispatchEvent(new CustomEvent('snowdesk:basemap-changed'));
    });

    // Recovery path for the micro-region (L4) overlay: if its layers are
    // gone but the cached GeoJSON is still in memory, rebuild them on
    // demand. The picker's L4 toggle dispatches this before making the
    // layers visible, so toggling Micro regions back on ALWAYS restores
    // them — even in the edge case where a style swap dropped the layers
    // and the styledata reinstall didn't re-add them. Mirrors the tail of
    // the styledata reinstall (selection + date repaint) for the regions
    // source specifically.
    document.addEventListener('snowdesk:regions-reinstall', () => {
      if (!geojsonCache || map.getLayer('regions-fill')) return;
      installRegionsLayers(geojsonCache);
      applyCountryFilters();
      if (selectedId !== null) {
        setRegionEmphasis(map, selectedId, { selected: true });
      }
      repaintAfterStyleSwap();
    });

    // SNOW-895: `refreshPopupForDate` lived here — it recoloured the region
    // popup's danger chip and relabelled its bulletin link as the scrubber
    // committed a new date, without a round trip. It returned on its second
    // line every single time, because the popup it refreshed could not be
    // opened. The `snowdesk:timelapse-state` listener that closed that popup
    // on playback went with it, for the same reason; the DETAIL popup a
    // resort or a favourite opens is not date-bound, so nothing replaces it.

    // Signal to sibling IIFEs (scrubber) that the map style + regions
    // source are ready and setFeatureState calls will now stick. The
    // scrubber awaits this before painting the boot-time ?d= state.
    if (resolveMapReady) resolveMapReady();

    // SNOW-1729: the map now answers 'snowdesk:region-open', and everything
    // its listener reaches (openRegion, selectFeature) is initialised. The
    // first-launch intro (map_intro.js) opens before this boot has got here,
    // so its Show me waits for this mark rather than asking a map not yet
    // listening. It is announced at the end of the boot, not beside the
    // listener: those consts sit further down, and an earlier dispatch
    // would reach them in their temporal dead zone.
    document.documentElement.dataset.mapReady = '';
    document.dispatchEvent(new CustomEvent('snowdesk:map-ready'));
  });
})();
