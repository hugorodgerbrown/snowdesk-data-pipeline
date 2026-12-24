// @ts-check
/*
 * static/js/resort_map.js — the resort page's "On the map" card (SNOW-1627).
 *
 * A still MapLibre map centred on the resort's pin, with the pin, inside a
 * link to the full map at the resort (`public/partials/_resort_map_card.html`).
 * It is a picture, not a second map application: no drag, no zoom, no
 * keyboard handling, so the page scrolls past it and a tap anywhere follows
 * the link. The options are the GPX Explorer backdrop's
 * (`explorer_core.backdropOptions`) with the resort's own centre and zoom,
 * and the credits start folded to the ⓘ the way `collapseAttribution` folds
 * the backdrop's. Both are restated here rather than loading the Explorer's
 * 1,600-line core onto a resort page for two small functions.
 *
 * ## The reader's own basemap
 *
 * Read once at boot, as `trip_map.js` does (SNOW-829): the key the map's
 * picker stores in `localStorage` resolved against the catalogue the page
 * emits (`#resort-basemaps`) by `basemap_style_core.resolveBasemap`, the
 * site default otherwise. The sources line under the page names the
 * basemap's credit; the server writes the default's, and this module swaps
 * in the resolved one's from the payload's `credits`.
 *
 * ## Past the Swiss border
 *
 * The default winter basemap is swisstopo's, blank outside Switzerland. As
 * the GPX Explorer does, the map is handed to `map_beyond_switzerland.js`
 * (`self.pwaBeyondSwitzerlandAttach`) with the container, which carries the
 * same data-* URLs as /map/'s `#map`; it splices the OpenStreetMap layers
 * and relief in on every style load. A resort in France, Austria or Italy
 * gets a map like the full map's.
 *
 * ## The ⓘ inside a link
 *
 * The attribution control lives inside the card's link, so a tap on it
 * would follow the link. A click inside a MapLibre control has its default
 * prevented, unless it landed on one of the control's own links (a
 * provider's credit), which then opens as it would anywhere.
 *
 * NO USER-FACING STRINGS. Nothing here writes words to the page: the
 * credit is a provider's proper name from the payload.
 *
 * ## Exports (frozen `self.pwaResortMapCore`)
 *
 *   ZOOM                        → the zoom the map opens at
 *   readPayload(doc)            → {center, name, credits}, or null
 *   readBasemaps(doc)           → the {key: url} catalogue, or null
 *   mapOptions(container, style, payload) → the Map constructor's options
 *   collapseAttribution(map)    → starts the credits folded
 *   keepControlClicks(link)     → a control's click does not follow the link
 *   init(doc)                   → draws the map; resolves with it, or null
 */

(function () {
  'use strict';

  /** The zoom the card opens at: the resort and the valleys around it. */
  var ZOOM = 10.5;

  /**
   * @typedef {Object} ResortMapPayload
   * @property {[number, number]} center The pin, as [lon, lat].
   * @property {string} name The resort's name.
   * @property {Object<string, string>} credits Each basemap key's credit.
   */

  /**
   * Read the card's payload (`#resort-map-payload`, written by
   * `apps.public.views.resort_detail`).
   *
   * @param {Document} doc
   * @returns {?ResortMapPayload} The payload, or null when it is missing
   *   or its centre is not two finite numbers.
   */
  function readPayload(doc) {
    var el = doc.getElementById('resort-map-payload');
    if (!el) return null;
    var parsed;
    try {
      parsed = JSON.parse(el.textContent || 'null');
    } catch (err) {
      return null;
    }
    if (!parsed || !Array.isArray(parsed.center) || parsed.center.length !== 2) {
      return null;
    }
    var lon = Number(parsed.center[0]);
    var lat = Number(parsed.center[1]);
    if (!Number.isFinite(lon) || !Number.isFinite(lat)) return null;
    return {
      center: [lon, lat],
      name: String(parsed.name || ''),
      credits: parsed.credits && typeof parsed.credits === 'object' ? parsed.credits : {},
    };
  }

  /**
   * Read the basemap catalogue the page emits (`#resort-basemaps`).
   *
   * @param {Document} doc
   * @returns {?Object<string, string>} The `{key: url}` catalogue, or null.
   */
  function readBasemaps(doc) {
    var el = doc.getElementById('resort-basemaps');
    if (!el) return null;
    try {
      var parsed = JSON.parse(el.textContent || 'null');
      return parsed && typeof parsed === 'object' ? parsed : null;
    } catch (err) {
      return null;
    }
  }

  /**
   * The Map constructor's options: the Explorer backdrop's, on the pin.
   *
   * @param {HTMLElement} container The map's element.
   * @param {(string|Object)} style The resolved style.
   * @param {ResortMapPayload} payload
   * @returns {Object} The options.
   */
  function mapOptions(container, style, payload) {
    return {
      container: container,
      style: style,
      center: payload.center.slice(),
      zoom: ZOOM,
      interactive: false,
      keyboard: false,
      attributionControl: { compact: true },
      fadeDuration: 0,
    };
  }

  /**
   * Start the map's compact attribution folded to its ⓘ.
   *
   * MapLibre opens a compact attribution the first time it has credits to
   * show; this folds it as soon as it opens and then lets go, so a tap on
   * the ⓘ still opens it (`explorer_core.collapseAttribution`'s rule).
   *
   * @param {{getContainer: () => HTMLElement, on: (type: string, listener: Function) => void, off: (type: string, listener: Function) => void}} map
   */
  function collapseAttribution(map) {
    var container = map.getContainer();
    function fold() {
      var credits = container.querySelector('.maplibregl-ctrl-attrib.maplibregl-compact');
      if (!credits) return;
      credits.classList.remove('maplibregl-compact-show');
      map.off('styledata', fold);
      map.off('sourcedata', fold);
    }
    map.on('styledata', fold);
    map.on('sourcedata', fold);
    fold();
  }

  /**
   * Keep a click on a MapLibre control from following the card's link.
   *
   * @param {HTMLElement} link The card's map link.
   */
  function keepControlClicks(link) {
    link.addEventListener('click', function (event) {
      var target = /** @type {?Element} */ (event.target);
      if (!target || !target.closest) return;
      if (!target.closest('.maplibregl-ctrl')) return;
      var inner = target.closest('a');
      if (inner && inner !== link) return;
      event.preventDefault();
    });
  }

  /**
   * Draw the card's map, if the page has one and MapLibre is loaded.
   *
   * @param {Document} doc
   * @returns {Promise<?Object>} The map, or null when nothing was drawn.
   */
  async function init(doc) {
    var container = /** @type {?HTMLElement} */ (doc.querySelector('[data-resort-map]'));
    var payload = readPayload(doc);
    var maplibre = /** @type {any} */ (self).maplibregl;
    var styleCore = /** @type {any} */ (self).pwaBasemapStyleCore;
    if (!container || !payload || !maplibre || !styleCore) return null;

    var stored = null;
    try {
      stored = localStorage.getItem(styleCore.STORAGE_KEY);
    } catch (err) {
      // Site data blocked: the default it is.
      stored = null;
    }
    var basemap = styleCore.resolveBasemap(
      stored,
      readBasemaps(doc),
      container.getAttribute('data-default-basemap-key'),
    );
    if (!basemap) return null;
    var style = basemap.url;
    try {
      style = await styleCore.resolveStyle(basemap.key, basemap.url);
    } catch (err) {
      style = basemap.url;
    }

    var map = new maplibre.Map(mapOptions(container, style, payload));
    collapseAttribution(map);
    new maplibre.Marker().setLngLat(payload.center).addTo(map);
    // The winter style past the Swiss border, as in the GPX Explorer:
    // without it a resort in France, Austria or Italy sits on a blank map.
    // Nothing when the script is absent or the container has no style URL.
    var attach = /** @type {any} */ (self).pwaBeyondSwitzerlandAttach;
    if (typeof attach === 'function') attach(map, container);

    var link = /** @type {?HTMLElement} */ (container.closest('a'));
    if (link) keepControlClicks(link);

    var credit = doc.querySelector('[data-resort-map-credit]');
    var name = payload.credits[basemap.key];
    if (credit && name) credit.textContent = name;
    return map;
  }

  self.pwaResortMapCore = Object.freeze({
    ZOOM: ZOOM,
    readPayload: readPayload,
    readBasemaps: readBasemaps,
    mapOptions: mapOptions,
    collapseAttribution: collapseAttribution,
    keepControlClicks: keepControlClicks,
    init: init,
  });

  if (typeof document !== 'undefined') {
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', function () {
        init(document);
      });
    } else {
      init(document);
    }
  }
})();
