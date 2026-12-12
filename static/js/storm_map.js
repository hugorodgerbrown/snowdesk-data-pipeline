// @ts-check
/*
 * static/js/storm_map.js — the storm page's map, on the winter basemap
 * (SNOW-1665).
 *
 * Draws the storm grid run with MapLibre on swisstopo's winter style, the
 * way the GPX Explorer and the resort page's map card build theirs. What it
 * draws comes from two json_script payloads in
 * templates/weather_site/_storm_map.html, built by
 * apps/weather_site/services/map_layers.py:
 *
 *   #storm-map-layers   {dots, outlines, bounds}: every grid point on every
 *                       day (a feature per point and day, with its `day`
 *                       and `band`), the storm regions' outlines and their
 *                       label points, and the box round the points.
 *   #storm-map-borders  {l1, l2, l4}: the EAWS borders, one collection each.
 *
 * ## Layers, bottom to top
 *
 * The three border levels, each shown while its checkbox
 * (`[data-border-toggle]`) is ticked; the dots, filtered to the shown day;
 * the outlines, ink on a white casing; their labels, bold ink on a white
 * halo above each region. The winter style's country and boundary labels
 * are hidden (layer ids matching HIDDEN_BASEMAP_LABELS), so they do not
 * collide with the dots; the basemap's own border lines stay.
 *
 * ## Colours come off the light map surface
 *
 * The map root carries `.map-surface-light`
 * (docs/decisions/the-map-surface-stays-light.md). Every colour is read off
 * that element's computed style, not `<html>`'s, so in dark mode the dots
 * keep the light palette the key shows while the card around them goes
 * dark. Over the tiles a snow dot gets a white ring; a dry one (under
 * 1 cm) stays small and muted, with none.
 *
 * ## A day switch
 *
 * `storm_days.js` owns the day tabs, the URL and the wind line and arrows.
 * When it shows a day it sets the root's `data-shown-day` and dispatches
 * DAY_EVENT on it; this module sets the dots layer's filter to that day.
 * The camera is left alone. Before the map has loaded, the load handler
 * reads `data-shown-day` itself.
 *
 * ## Moving the map
 *
 * Drag to pan, scroll or pinch to zoom, and MapLibre's zoom buttons.
 * Rotation and pitch are off. The reset button
 * (`[data-storm-map-reset]`) frames every point again. The credits are a
 * compact attribution, folded at start by
 * `explorer_core.collapseAttribution`.
 *
 * ## Past the Swiss border
 *
 * As in the GPX Explorer, the map is handed to `map_beyond_switzerland.js`
 * (`self.pwaBeyondSwitzerlandAttach`) with the root, which carries the
 * data-* URLs `explorer/partials/_beyond_switzerland_attrs.html` renders.
 *
 * NO USER-FACING STRINGS: the region names are data from the payload, and
 * every word on the page is rendered by the template.
 *
 * ## Exports (frozen `self.pwaStormMapCore`)
 *
 *   DAY_EVENT, LAYERS, FIT_PADDING, HIDDEN_BASEMAP_LABELS
 *   readJson(doc, id)            → the parsed json_script payload, or null
 *   readColours(surface)         → the paint colours, off the light surface
 *   dayFilter(day)               → the dots layer's filter for a day
 *   dotsPaint(colours)           → the dots layer's paint
 *   addLayers(map, layers, borders, colours, toggles, day) → adds them all
 *   showDay(map, day)            → filters the dots to a day
 *   setBorder(map, level, on)    → shows or hides a border level
 *   hideBasemapLabels(map)       → hides the country and boundary labels
 *   mapOptions(container, style, bounds) → the Map constructor's options
 *   init(doc)                    → draws the map; the map, or null
 *
 * The map itself is `self.pwaStormMap`, for the browser test and the console.
 */

(function () {
  'use strict';

  /** The event storm_days.js dispatches on the map root to show a day. */
  var DAY_EVENT = 'storm-map:day';

  /** Every source and layer id this module adds. */
  var LAYERS = Object.freeze({
    dots: 'storm-dots',
    outlines: 'storm-outlines',
    outlineCasing: 'storm-outline-casing',
    outline: 'storm-outline',
    label: 'storm-outline-label',
    border: Object.freeze({ l1: 'storm-border-l1', l2: 'storm-border-l2', l4: 'storm-border-l4' }),
  });

  /** Padding round the points when the map frames them, in px. */
  var FIT_PADDING = 24;

  /** The winter style's layers hidden under the dots: country names, border labels. */
  var HIDDEN_BASEMAP_LABELS = /country|boundary_label/;

  /** The snow bands, as map_layers.BANDS names them, dry first. */
  var BANDS = ['snow-dry', 'snow-1', 'snow-2', 'snow-3', 'snow-4', 'snow-5'];

  /**
   * Each token's light value from src/css/main.css, used only when the
   * surface yields none (a stylesheet that did not load).
   */
  var FALLBACK = Object.freeze({
    'snow-dry': '#9c978d',
    'snow-1': '#93c5fd',
    'snow-2': '#60a5fa',
    'snow-3': '#2563eb',
    'snow-4': '#1e3a8a',
    'snow-5': '#7c3aed',
    'text-1': '#1a1916',
    'text-3': '#6e6b65',
  });

  /** The ring round a snow dot, the outline's casing and the label's halo. */
  var WHITE = '#ffffff';

  /** Dot sizes, in px: a point with snow and its ring, and a dry one. */
  var DOT = Object.freeze({ radius: 3.6, stroke: 1.1, dryRadius: 1.3, dryOpacity: 0.8 });

  /** A bold face the swisstopo glyph server serves. */
  var LABEL_FONT = ['Frutiger Neue Bold'];

  /**
   * Each border level's line width, in px, and opacity, all in text-3: the
   * SVG's --color-border hairline vanished over the tiles.
   */
  var BORDER_LINES = Object.freeze({
    l4: { width: 0.6, opacity: 0.45 },
    l2: { width: 1, opacity: 0.6 },
    l1: { width: 1.4, opacity: 0.85 },
  });

  /**
   * Read a json_script payload.
   *
   * @param {Document} doc
   * @param {string} id The script element's id.
   * @returns {any} The parsed value, or null when missing or malformed.
   */
  function readJson(doc, id) {
    var el = doc.getElementById(id);
    if (!el) return null;
    try {
      return JSON.parse(el.textContent || 'null');
    } catch (err) {
      return null;
    }
  }

  /**
   * Read the paint colours off the light map surface.
   *
   * @param {Element} surface The `.map-surface-light` root.
   * @returns {Object<string, string>} Each token's colour, keyed as FALLBACK.
   */
  function readColours(surface) {
    var style = self.getComputedStyle(surface);
    /** @type {Object<string, string>} */
    var colours = {};
    Object.keys(FALLBACK).forEach(function (token) {
      var value = style.getPropertyValue('--color-' + token).trim();
      colours[token] = value || FALLBACK[/** @type {keyof typeof FALLBACK} */ (token)];
    });
    return colours;
  }

  /**
   * The dots layer's filter: the shown day's features.
   *
   * @param {string} day The day, as YYYY-MM-DD.
   * @returns {Array<any>} A MapLibre filter expression.
   */
  function dayFilter(day) {
    return ['==', ['get', 'day'], day];
  }

  /**
   * The dots layer's paint: a band colour each, with a white ring, and
   * dry points small, muted and unringed.
   *
   * @param {Object<string, string>} colours From readColours.
   * @returns {Object<string, any>} The paint properties.
   */
  function dotsPaint(colours) {
    /** @type {Array<any>} */
    var match = ['match', ['get', 'band']];
    BANDS.forEach(function (band) {
      match.push(band, colours[band]);
    });
    match.push(colours['snow-dry']);
    var dry = ['==', ['get', 'band'], 'snow-dry'];
    return {
      'circle-color': match,
      'circle-radius': ['case', dry, DOT.dryRadius, DOT.radius],
      'circle-opacity': ['case', dry, DOT.dryOpacity, 1],
      'circle-stroke-color': WHITE,
      'circle-stroke-width': ['case', dry, 0, DOT.stroke],
    };
  }

  /**
   * Show or hide one border level.
   *
   * @param {any} map The MapLibre map.
   * @param {string} level `l1`, `l2` or `l4`.
   * @param {boolean} on Whether to show it.
   */
  function setBorder(map, level, on) {
    var id = LAYERS.border[/** @type {'l1'|'l2'|'l4'} */ (level)];
    if (!id || !map.getLayer(id)) return;
    map.setLayoutProperty(id, 'visibility', on ? 'visible' : 'none');
  }

  /**
   * Filter the dots to one day. Nothing before the layer exists.
   *
   * @param {any} map The MapLibre map.
   * @param {?string} day The day, as YYYY-MM-DD.
   */
  function showDay(map, day) {
    if (!day || !map.getLayer(LAYERS.dots)) return;
    map.setFilter(LAYERS.dots, dayFilter(day));
  }

  /**
   * Hide the winter style's country and boundary labels, which the dots
   * would collide with. Safe to call on every styledata.
   *
   * @param {any} map The MapLibre map.
   */
  function hideBasemapLabels(map) {
    var style = map.getStyle && map.getStyle();
    var layers = (style && style.layers) || [];
    layers.forEach(function (/** @type {{id: string, type: string}} */ layer) {
      // Labels only: a border line whose id names a country stays drawn.
      if (layer.type !== 'symbol' || !HIDDEN_BASEMAP_LABELS.test(layer.id)) return;
      if (map.getLayoutProperty(layer.id, 'visibility') === 'none') return;
      map.setLayoutProperty(layer.id, 'visibility', 'none');
    });
  }

  /**
   * Add every source and layer: the borders, the dots, the outlines and
   * their labels. Nothing if the dots are already there.
   *
   * @param {any} map The MapLibre map.
   * @param {{dots: any, outlines: any}} layers From #storm-map-layers.
   * @param {?Object<string, any>} borders From #storm-map-borders.
   * @param {Object<string, string>} colours From readColours.
   * @param {Object<string, boolean>} toggles Each border level's checkbox.
   * @param {?string} day The shown day.
   */
  function addLayers(map, layers, borders, colours, toggles, day) {
    if (map.getLayer(LAYERS.dots)) return;
    ['l4', 'l2', 'l1'].forEach(function (level) {
      var data = borders && borders[level];
      if (!data) return;
      var id = LAYERS.border[/** @type {'l1'|'l2'|'l4'} */ (level)];
      var line = BORDER_LINES[/** @type {'l1'|'l2'|'l4'} */ (level)];
      map.addSource(id, { type: 'geojson', data: data });
      map.addLayer({
        id: id,
        type: 'line',
        source: id,
        layout: { visibility: toggles[level] ? 'visible' : 'none', 'line-join': 'round' },
        paint: {
          'line-color': colours['text-3'],
          'line-width': line.width,
          'line-opacity': line.opacity,
        },
      });
    });
    map.addSource(LAYERS.dots, { type: 'geojson', data: layers.dots });
    map.addLayer({
      id: LAYERS.dots,
      type: 'circle',
      source: LAYERS.dots,
      filter: dayFilter(day || ''),
      layout: { 'circle-sort-key': ['get', 'cm'] },
      paint: dotsPaint(colours),
    });
    map.addSource(LAYERS.outlines, { type: 'geojson', data: layers.outlines });
    var outline = ['==', ['get', 'kind'], 'outline'];
    map.addLayer({
      id: LAYERS.outlineCasing,
      type: 'line',
      source: LAYERS.outlines,
      filter: outline,
      layout: { 'line-join': 'round' },
      paint: { 'line-color': WHITE, 'line-width': 3.6, 'line-opacity': 0.8 },
    });
    map.addLayer({
      id: LAYERS.outline,
      type: 'line',
      source: LAYERS.outlines,
      filter: outline,
      layout: { 'line-join': 'round' },
      paint: { 'line-color': colours['text-1'], 'line-width': 1.6 },
    });
    map.addLayer({
      id: LAYERS.label,
      type: 'symbol',
      source: LAYERS.outlines,
      filter: ['==', ['get', 'kind'], 'label'],
      layout: {
        'text-field': ['get', 'name'],
        'text-font': LABEL_FONT,
        'text-size': 13,
        'text-anchor': 'bottom',
        'text-offset': [0, -0.4],
        'text-variable-anchor': ['bottom', 'top', 'left', 'right'],
      },
      paint: {
        'text-color': colours['text-1'],
        'text-halo-color': WHITE,
        'text-halo-width': 1.6,
      },
    });
  }

  /**
   * The Map constructor's options: framed on the points, no rotation or
   * pitch, compact credits.
   *
   * @param {HTMLElement} container The element MapLibre draws into.
   * @param {string} style The winter style's URL.
   * @param {Array<Array<number>>} bounds `[[w, s], [e, n]]`.
   * @returns {Object<string, any>} The options.
   */
  function mapOptions(container, style, bounds) {
    return {
      container: container,
      style: style,
      bounds: bounds,
      fitBoundsOptions: { padding: FIT_PADDING },
      attributionControl: { compact: true },
      dragRotate: false,
      pitchWithRotate: false,
      touchPitch: false,
      maxPitch: 0,
      fadeDuration: 0,
    };
  }

  /**
   * Read which border levels are ticked.
   *
   * @param {Document} doc
   * @returns {Object<string, boolean>} Each level's checkbox state.
   */
  function readToggles(doc) {
    /** @type {Object<string, boolean>} */
    var toggles = {};
    doc.querySelectorAll('[data-border-toggle]').forEach(function (box) {
      var input = /** @type {HTMLInputElement} */ (box);
      toggles[input.getAttribute('data-border-toggle') || ''] = input.checked;
    });
    return toggles;
  }

  /**
   * Draw the storm map, if the page has one and MapLibre is loaded.
   *
   * @param {Document} doc
   * @returns {?Object} The map, or null when nothing was drawn.
   */
  function init(doc) {
    var root = /** @type {?HTMLElement} */ (doc.querySelector('[data-storm-map]'));
    var canvas = /** @type {?HTMLElement} */ (doc.querySelector('[data-storm-map-canvas]'));
    var layers = readJson(doc, 'storm-map-layers');
    var maplibre = /** @type {any} */ (self).maplibregl;
    if (!root || !canvas || !layers || !maplibre) return null;
    var style = root.getAttribute('data-style-url') || '';
    var bounds = layers.bounds;
    var borders = readJson(doc, 'storm-map-borders');

    var map = new maplibre.Map(mapOptions(canvas, style, bounds));
    var explorer = /** @type {any} */ (self).pwaExplorerCore;
    if (explorer) explorer.collapseAttribution(map);
    if (map.touchZoomRotate) map.touchZoomRotate.disableRotation();
    if (map.keyboard) map.keyboard.disableRotation();
    map.addControl(new maplibre.NavigationControl({ showCompass: false }), 'top-right');
    // The winter style past the Swiss border, as in the GPX Explorer.
    var attach = /** @type {any} */ (self).pwaBeyondSwitzerlandAttach;
    if (typeof attach === 'function') attach(map, root);

    var shown = /** @type {HTMLElement} */ (root);
    var surface = /** @type {Element} */ (root.closest('.map-surface-light') || root);
    map.on('styledata', function () {
      hideBasemapLabels(map);
    });
    map.on('load', function () {
      addLayers(
        map,
        layers,
        borders,
        readColours(surface),
        readToggles(doc),
        shown.getAttribute('data-shown-day'),
      );
    });

    root.addEventListener(DAY_EVENT, function (event) {
      var detail = /** @type {CustomEvent} */ (event).detail;
      showDay(map, detail && detail.day);
    });
    doc.querySelectorAll('[data-border-toggle]').forEach(function (box) {
      box.addEventListener('change', function () {
        var input = /** @type {HTMLInputElement} */ (box);
        setBorder(map, input.getAttribute('data-border-toggle') || '', input.checked);
      });
    });
    // For the browser test (tests/e2e/test_storm_map.py) and the console.
    self.pwaStormMap = map;
    var reset = doc.querySelector('[data-storm-map-reset]');
    if (reset) {
      reset.addEventListener('click', function () {
        map.fitBounds(bounds, { padding: FIT_PADDING });
      });
    }
    return map;
  }

  self.pwaStormMapCore = Object.freeze({
    DAY_EVENT: DAY_EVENT,
    LAYERS: LAYERS,
    FIT_PADDING: FIT_PADDING,
    HIDDEN_BASEMAP_LABELS: HIDDEN_BASEMAP_LABELS,
    readJson: readJson,
    readColours: readColours,
    dayFilter: dayFilter,
    dotsPaint: dotsPaint,
    addLayers: addLayers,
    showDay: showDay,
    setBorder: setBorder,
    hideBasemapLabels: hideBasemapLabels,
    mapOptions: mapOptions,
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
