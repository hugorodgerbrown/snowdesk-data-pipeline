// @ts-check
/*
 * static/js/storm_map.js — the storm page's map, on the winter basemap
 * (SNOW-1665).
 *
 * Draws the storm grid run with MapLibre on swisstopo's winter style, the
 * way the GPX Explorer and the resort page's map card build theirs. What it
 * draws comes from two json_script payloads in
 * templates/weather_site/_weather_map.html, built by
 * apps/weather_site/services/map_layers.py:
 *
 *   #storm-map-layers   {dots, outlines, fronts, bounds}: every grid point
 *                       on every day (a feature per point and day, with its
 *                       `day` and `band`), the storm regions' outlines and
 *                       their label points (a pair per region and storm day,
 *                       with its `day`), the fronts (a line per 6-hour
 *                       snapshot, with its `day`, `kind` and `opacity`;
 *                       Beta) and the box round the points.
 *   #storm-map-borders  the EAWS micro-region (L4) borders, one collection.
 *   #storm-map-climate-bands  the three climate bands (Northern, Inner and
 *                       Southern Alps): an area per band, with its `band`
 *                       and `kind: "area"`, and a label point inside it,
 *                       `kind: "label"`, with its `name`. Not per day.
 *
 * ## Layers, bottom to top
 *
 * The climate bands, always drawn: a faint fill per band, each its own
 * tint, and a thin line round it, a shade stronger; the micro-region (L4)
 * borders, always drawn; the dots, filtered to the
 * shown day; the timeline's hour of dots (SNOW-1693), hidden until used; the fronts (SNOW-1676, Beta), each snapshot a line on a white
 * casing, red warm, blue cold, purple occluded, the day's later snapshots
 * stronger, filtered to the shown day;
 * the climate bands' names, in each band's colour on a white halo, above
 * the dots so a dense grid does not cut them up;
 * the outlines, ink on a white casing; their labels, bold ink on a white
 * halo above each region. The outlines and labels are filtered to the shown
 * day too, so a region is drawn only on its storm's days. The winter style's country and boundary labels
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
 * DAY_EVENT on it; this module sets the dots', fronts', outlines' and
 * labels' filters to that day.
 * The camera is left alone. Before the style has loaded, the style.load
 * handler reads `data-shown-day` itself.
 *
 * ## Hour by hour (SNOW-1693)
 *
 * The page opens in daily mode, as above. Once the timeline
 * (`storm_timeline.js`) is used, `showHour(map, hour, snapshotAt)` puts the
 * map in hourly mode: the hour's dots go in the `storm-dots-hour` source,
 * drawn as the daily dots are, the daily dots are hidden, and both front
 * layers show only the snapshot whose `at` is `snapshotAt` (none before the
 * first snapshot). In hourly mode DAY_EVENT refilters only the outlines and
 * their labels, so a day change never brings back the daily dots or the
 * day's fronts. The mode and hour are applied again after a style reload.
 *
 * ## Drawn once the style is in, not the tiles
 *
 * The layers go on at `style.load`, as soon as the winter style is parsed.
 * MapLibre's `load` waits for every tile in view, so the dots waited on
 * the basemap and, with one tile stalled, never came.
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
 *   DAY_EVENT, LAYERS, FIT_PADDING, HIDDEN_BASEMAP_LABELS, FADE_KEY, REGIONS_KEY
 *   readJson(doc, id)            → the parsed json_script payload, or null
 *   readColours(surface)         → the paint colours, off the light surface
 *   dayFilter(day)               → the dots layer's filter for a day
 *   dotsPaint(colours)           → the dots layer's paint
 *   climateColour(colours)       → a climate band's colour, by its `band`
 *   addLayers(map, layers, borders, colours, day, climate) → adds them all
 *   outlineFilter(kind, day)     → an outline or label layer's filter for a day
 *   frontsPaint(colours)         → the front line layer's paint
 *   showDay(map, day)            → filters the dots, fronts and outlines to a day
 *   showOutlines(map, day)       → filters the outlines and labels alone to a day
 *   snapshotFilter(at)           → a front layer's filter for one snapshot
 *   showHour(map, hour, snapshotAt) → hourly mode: the hour's dots and snapshot
 *   isHourly(map)                → whether showHour has put the map in hourly mode
 *   hideBasemapLabels(map)       → hides the country and boundary labels
 *   setFade(map, percent)        → lays or sets the white veil over the tiles
 *   setRegions(map, percent)     → sets the climate bands' strength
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
    dotsHour: 'storm-dots-hour',
    fronts: 'storm-fronts',
    frontCasing: 'storm-front-casing',
    front: 'storm-front',
    outlines: 'storm-outlines',
    outlineCasing: 'storm-outline-casing',
    outline: 'storm-outline',
    label: 'storm-outline-label',
    border: 'storm-border',
    climate: 'storm-climate-bands',
    climateFill: 'storm-climate-fill',
    climateLine: 'storm-climate-line',
    climateLabel: 'storm-climate-label',
    fade: 'storm-fade',
  });

  /** Where the map fade slider's setting is kept, as a percentage. */
  var FADE_KEY = 'snowdesk:storm-map-fade';

  /**
   * Where the regions slider's setting is kept: the climate bands' strength,
   * as a percentage of CLIMATE's full fill, line and name opacity.
   */
  var REGIONS_KEY = 'snowdesk:storm-map-regions';

  /** A box over the whole drawn world, for the white veil that fades the tiles. */
  var FADE_BOX = Object.freeze({
    type: 'Feature',
    properties: {},
    geometry: {
      type: 'Polygon',
      coordinates: [[[-180, -85], [180, -85], [180, 85], [-180, 85], [-180, -85]]],
    },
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
    'front-warm': '#dc2626',
    'front-cold': '#1d4ed8',
    'front-occluded': '#9333ea',
    'climate-north': '#0f766e',
    'climate-inner': '#b45309',
    'climate-south': '#7a5c7e',
    'text-1': '#1a1916',
    'text-3': '#6e6b65',
  });

  /** The ring round a snow dot, the outline's casing and the label's halo. */
  var WHITE = '#ffffff';

  /**
   * Dot sizes, in px, at zoom 5, 7 and 10: a point with snow, its ring and a
   * dry one. They grow with the zoom (Hugo, 12 Dec 2026), so the whole Alps
   * on a phone is not one blob and a valley zoomed in still reads.
   */
  var DOT = Object.freeze({
    zooms: [5, 7, 10],
    radius: [1.8, 3.6, 7],
    stroke: [0.6, 1.1, 1.6],
    dryRadius: [0.8, 1.3, 2.5],
    dryOpacity: 0.8,
  });

  /**
   * A paint value that grows with the zoom through DOT.zooms.
   *
   * @param {Array<any>} values One value (or expression) per zoom stop.
   * @returns {Array<any>}
   */
  function byZoom(values) {
    /** @type {Array<any>} */
    var stops = ['interpolate', ['linear'], ['zoom']];
    DOT.zooms.forEach(function (zoom, index) {
      stops.push(zoom, values[index]);
    });
    return stops;
  }

  /** The front kinds, as map_layers.fronts names them; each a front-* token. */
  var FRONT_KINDS = ['warm', 'cold', 'occluded'];

  /** A front line's width and its white casing's, in px. */
  var FRONT_LINE = Object.freeze({ width: 3, casing: 5.4, casingOpacity: 0.8 });

  /** The climate bands, as map_layers.climate_bands names them; each a climate-* token. */
  var CLIMATE_BANDS = ['north', 'inner', 'south'];

  /**
   * A climate band's fill opacity, its line's width, in px, and opacity, and
   * its name's size and spacing: faint enough that the dots and fronts on
   * top still lead.
   */
  var CLIMATE = Object.freeze({
    fillOpacity: 0.12,
    lineWidth: 1.5,
    lineOpacity: 0.55,
    textSize: 12,
    letterSpacing: 0.12,
  });

  /** An empty GeoJSON collection, for a payload that lacks a layer. */
  function emptyCollection() {
    return { type: 'FeatureCollection', features: [] };
  }

  /** A bold face the swisstopo glyph server serves. */
  var LABEL_FONT = ['Frutiger Neue Bold'];

  /**
   * The border line's width, in px, and opacity, in text-3: the SVG's
   * --color-border hairline vanished over the tiles.
   */
  var BORDER_LINE = Object.freeze({ width: 0.6, opacity: 0.45 });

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
   * The filter for the outline or label layer on one day.
   *
   * @param {string} kind `outline` or `label`.
   * @param {string} day The day, as YYYY-MM-DD.
   * @returns {Array<any>} The MapLibre filter expression.
   */
  function outlineFilter(kind, day) {
    return ['all', ['==', ['get', 'kind'], kind], dayFilter(day)];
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
      'circle-radius': byZoom(
        DOT.zooms.map(function (_zoom, index) {
          return ['case', dry, DOT.dryRadius[index], DOT.radius[index]];
        }),
      ),
      'circle-opacity': ['case', dry, DOT.dryOpacity, 1],
      'circle-stroke-color': WHITE,
      // MapLibre needs the zoom curve outermost, so the case sits in each stop.
      'circle-stroke-width': byZoom(
        DOT.stroke.map(function (width) {
          return ['case', dry, 0, width];
        }),
      ),
    };
  }

  /**
   * The front line layer's paint: a colour by kind, the snapshot's opacity.
   *
   * @param {Object<string, string>} colours From readColours.
   * @returns {Object<string, any>} The paint properties.
   */
  function frontsPaint(colours) {
    /** @type {Array<any>} */
    var match = ['match', ['get', 'kind']];
    FRONT_KINDS.forEach(function (kind) {
      match.push(kind, colours['front-' + kind]);
    });
    match.push(colours['front-occluded']);
    return {
      'line-color': match,
      'line-width': FRONT_LINE.width,
      'line-opacity': ['get', 'opacity'],
    };
  }

  /**
   * A climate band's colour, matched on its `band`.
   *
   * @param {Object<string, string>} colours From readColours.
   * @returns {Array<any>} A MapLibre `match` expression.
   */
  function climateColour(colours) {
    /** @type {Array<any>} */
    var match = ['match', ['get', 'band']];
    CLIMATE_BANDS.forEach(function (band) {
      match.push(band, colours['climate-' + band]);
    });
    match.push(colours['text-3']);
    return match;
  }

  /**
   * Add the climate bands' fill and line, under the borders and dots.
   *
   * @param {any} map The MapLibre map.
   * @param {?Object<string, any>} climate From #storm-map-climate-bands.
   * @param {Object<string, string>} colours From readColours.
   */
  function addClimateAreas(map, climate, colours) {
    map.addSource(LAYERS.climate, { type: 'geojson', data: climate || emptyCollection() });
    var area = ['==', ['get', 'kind'], 'area'];
    map.addLayer({
      id: LAYERS.climateFill,
      type: 'fill',
      source: LAYERS.climate,
      filter: area,
      paint: { 'fill-color': climateColour(colours), 'fill-opacity': CLIMATE.fillOpacity },
    });
    map.addLayer({
      id: LAYERS.climateLine,
      type: 'line',
      source: LAYERS.climate,
      filter: area,
      layout: { 'line-join': 'round' },
      paint: {
        'line-color': climateColour(colours),
        'line-width': CLIMATE.lineWidth,
        'line-opacity': CLIMATE.lineOpacity,
      },
    });
  }

  /**
   * Add the climate bands' names, at their label points, above the dots.
   *
   * @param {any} map The MapLibre map.
   * @param {Object<string, string>} colours From readColours.
   */
  function addClimateLabels(map, colours) {
    map.addLayer({
      id: LAYERS.climateLabel,
      type: 'symbol',
      source: LAYERS.climate,
      filter: ['==', ['get', 'kind'], 'label'],
      layout: {
        'text-field': ['get', 'name'],
        'text-font': LABEL_FONT,
        'text-size': CLIMATE.textSize,
        'text-letter-spacing': CLIMATE.letterSpacing,
        'text-transform': 'uppercase',
      },
      paint: {
        'text-color': climateColour(colours),
        'text-halo-color': WHITE,
        'text-halo-width': 1.6,
      },
    });
  }

  /**
   * Filter the storm outlines and their labels to one day. Nothing before
   * the layers exist.
   *
   * @param {any} map The MapLibre map.
   * @param {?string} day The day, as YYYY-MM-DD.
   */
  function showOutlines(map, day) {
    if (!day || !map.getLayer(LAYERS.outline)) return;
    map.setFilter(LAYERS.outlineCasing, outlineFilter('outline', day));
    map.setFilter(LAYERS.outline, outlineFilter('outline', day));
    map.setFilter(LAYERS.label, outlineFilter('label', day));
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
    map.setFilter(LAYERS.frontCasing, dayFilter(day));
    map.setFilter(LAYERS.front, dayFilter(day));
    showOutlines(map, day);
  }

  /**
   * Each map's hourly state, once showHour has put it in hourly mode: the
   * hour's dots and its front snapshot.
   *
   * @type {WeakMap<object, {hour: any, snapshotAt: ?string}>}
   */
  var HOURLY = new WeakMap();

  /**
   * A front layer's filter in hourly mode: one snapshot's lines, or none.
   *
   * @param {?string} at The snapshot's `at`, or null before the first.
   * @returns {Array<any>} A MapLibre filter expression.
   */
  function snapshotFilter(at) {
    return ['==', ['get', 'at'], at || ''];
  }

  /**
   * Whether showHour has put the map in hourly mode.
   *
   * @param {any} map The MapLibre map.
   * @returns {boolean}
   */
  function isHourly(map) {
    return HOURLY.has(map);
  }

  /**
   * Hourly mode: draw one hour's dots in place of the day's, and the fronts
   * of one snapshot. Kept for the style.load handler, so before the layers
   * exist it only records the hour.
   *
   * @param {any} map The MapLibre map.
   * @param {any} hour The hour's dots, a FeatureCollection of points with
   *     `band` and `cm`, snowier last.
   * @param {?string} snapshotAt The latest front snapshot's `at` at or
   *     before the hour, or null.
   */
  function showHour(map, hour, snapshotAt) {
    HOURLY.set(map, { hour: hour, snapshotAt: snapshotAt });
    if (!map.getLayer(LAYERS.dotsHour)) return;
    map.getSource(LAYERS.dotsHour).setData(hour);
    map.setLayoutProperty(LAYERS.dots, 'visibility', 'none');
    map.setLayoutProperty(LAYERS.dotsHour, 'visibility', 'visible');
    map.setFilter(LAYERS.frontCasing, snapshotFilter(snapshotAt));
    map.setFilter(LAYERS.front, snapshotFilter(snapshotAt));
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
   * Add every source and layer: the climate bands, the borders, the dots,
   * the bands' names, the fronts, the outlines and their labels. Nothing if
   * the dots are already there.
   *
   * @param {any} map The MapLibre map.
   * @param {{dots: any, outlines: any, fronts?: any}} layers From #storm-map-layers.
   * @param {?Object<string, any>} borders From #storm-map-borders.
   * @param {Object<string, string>} colours From readColours.
   * @param {?string} day The shown day.
   * @param {?Object<string, any>} [climate] From #storm-map-climate-bands;
   *     none draws no bands.
   */
  function addLayers(map, layers, borders, colours, day, climate) {
    if (map.getLayer(LAYERS.dots)) return;
    addClimateAreas(map, climate || null, colours);
    if (borders) {
      map.addSource(LAYERS.border, { type: 'geojson', data: borders });
      map.addLayer({
        id: LAYERS.border,
        type: 'line',
        source: LAYERS.border,
        layout: { 'line-join': 'round' },
        paint: {
          'line-color': colours['text-3'],
          'line-width': BORDER_LINE.width,
          'line-opacity': BORDER_LINE.opacity,
        },
      });
    }
    map.addSource(LAYERS.dots, { type: 'geojson', data: layers.dots });
    map.addLayer({
      id: LAYERS.dots,
      type: 'circle',
      source: LAYERS.dots,
      filter: dayFilter(day || ''),
      layout: { 'circle-sort-key': ['get', 'cm'] },
      paint: dotsPaint(colours),
    });
    // The timeline's hour (SNOW-1693), hidden until showHour fills it.
    map.addSource(LAYERS.dotsHour, { type: 'geojson', data: emptyCollection() });
    map.addLayer({
      id: LAYERS.dotsHour,
      type: 'circle',
      source: LAYERS.dotsHour,
      layout: { 'circle-sort-key': ['get', 'cm'], visibility: 'none' },
      paint: dotsPaint(colours),
    });
    addClimateLabels(map, colours);
    map.addSource(LAYERS.fronts, {
      type: 'geojson',
      data: layers.fronts || emptyCollection(),
    });
    map.addLayer({
      id: LAYERS.frontCasing,
      type: 'line',
      source: LAYERS.fronts,
      filter: dayFilter(day || ''),
      layout: { 'line-join': 'round', 'line-cap': 'round' },
      paint: {
        'line-color': WHITE,
        'line-width': FRONT_LINE.casing,
        'line-opacity': ['*', FRONT_LINE.casingOpacity, ['get', 'opacity']],
      },
    });
    map.addLayer({
      id: LAYERS.front,
      type: 'line',
      source: LAYERS.fronts,
      filter: dayFilter(day || ''),
      layout: { 'line-join': 'round', 'line-cap': 'round' },
      paint: frontsPaint(colours),
    });
    map.addSource(LAYERS.outlines, { type: 'geojson', data: layers.outlines });
    var outline = outlineFilter('outline', day || '');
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
      filter: outlineFilter('label', day || ''),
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
   * A slider's stored setting, as a percentage, or null when none is kept
   * (or storage is refused).
   *
   * @param {string} [key] FADE_KEY (the default) or REGIONS_KEY.
   * @returns {?number}
   */
  function storedFade(key) {
    try {
      var raw = self.localStorage.getItem(key || FADE_KEY);
      var value = raw === null ? NaN : Number(raw);
      return isNaN(value) ? null : value;
    } catch (error) {
      return null;
    }
  }

  /**
   * Keep a slider's setting for the next visit. Storage refused: nothing kept.
   *
   * @param {number} percent
   * @param {string} [key] FADE_KEY (the default) or REGIONS_KEY.
   */
  function storeFade(percent, key) {
    try {
      self.localStorage.setItem(key || FADE_KEY, String(percent));
    } catch (error) {
      // Private mode or storage off: the fade lasts this visit only.
    }
  }

  /**
   * Lay the white veil over the tiles, under the climate bands, borders and
   * dots, or set how opaque it is.
   *
   * @param {any} map The MapLibre map.
   * @param {number} percent 0 (tiles as they are) to 85.
   */
  function setFade(map, percent) {
    var opacity = Math.max(0, Math.min(percent, 100)) / 100;
    if (map.getLayer(LAYERS.fade)) {
      map.setPaintProperty(LAYERS.fade, 'fill-opacity', opacity);
      return;
    }
    if (!map.getLayer(LAYERS.dots)) return;
    map.addSource(LAYERS.fade, { type: 'geojson', data: FADE_BOX });
    var below = map.getLayer(LAYERS.climateFill)
      ? LAYERS.climateFill
      : map.getLayer(LAYERS.border)
        ? LAYERS.border
        : LAYERS.dots;
    map.addLayer(
      {
        id: LAYERS.fade,
        type: 'fill',
        source: LAYERS.fade,
        paint: { 'fill-color': WHITE, 'fill-opacity': opacity },
      },
      below,
    );
  }

  /**
   * Set the climate bands' strength: their fill, line and names at
   * ``percent`` of CLIMATE's opacities (Hugo, 19 Dec 2026: at full strength
   * the bands drew the eye from the snow dots). Nothing before the layers exist.
   *
   * @param {any} map The MapLibre map.
   * @param {number} percent 0 (hidden) to 100 (CLIMATE as set).
   */
  function setRegions(map, percent) {
    if (!map.getLayer(LAYERS.climateFill)) return;
    var share = Math.max(0, Math.min(percent, 100)) / 100;
    map.setPaintProperty(LAYERS.climateFill, 'fill-opacity', CLIMATE.fillOpacity * share);
    map.setPaintProperty(LAYERS.climateLine, 'line-opacity', CLIMATE.lineOpacity * share);
    map.setPaintProperty(LAYERS.climateLabel, 'text-opacity', share);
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
    var climate = readJson(doc, 'storm-map-climate-bands');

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
    var fade = /** @type {?HTMLInputElement} */ (root.querySelector('[data-storm-map-fade]'));
    var regions = /** @type {?HTMLInputElement} */ (
      root.querySelector('[data-storm-map-regions]')
    );
    var surface = /** @type {Element} */ (root.closest('.map-surface-light') || root);
    map.on('styledata', function () {
      hideBasemapLabels(map);
    });
    // style.load, not load: MapLibre fires load only once every tile in view
    // is in, so on a slow link the dots, borders and fade waited on the
    // basemap and never came if a tile stalled (Hugo, 13 Dec 2026).
    map.on('style.load', function () {
      addLayers(
        map,
        layers,
        borders,
        readColours(surface),
        shown.getAttribute('data-shown-day'),
        climate,
      );
      var hourly = HOURLY.get(map);
      if (hourly) showHour(map, hourly.hour, hourly.snapshotAt);
      if (fade) setFade(map, Number(fade.value));
      if (regions) setRegions(map, Number(regions.value));
    });
    if (fade) {
      var kept = storedFade();
      if (kept !== null) fade.value = String(kept);
      fade.addEventListener('input', function () {
        var input = /** @type {HTMLInputElement} */ (fade);
        setFade(map, Number(input.value));
        storeFade(Number(input.value));
      });
    }
    if (regions) {
      var keptRegions = storedFade(REGIONS_KEY);
      if (keptRegions !== null) regions.value = String(keptRegions);
      regions.addEventListener('input', function () {
        var input = /** @type {HTMLInputElement} */ (regions);
        setRegions(map, Number(input.value));
        storeFade(Number(input.value), REGIONS_KEY);
      });
    }

    root.addEventListener(DAY_EVENT, function (event) {
      var detail = /** @type {CustomEvent} */ (event).detail;
      // In hourly mode the timeline owns the dots and fronts.
      if (isHourly(map)) showOutlines(map, detail && detail.day);
      else showDay(map, detail && detail.day);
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
    outlineFilter: outlineFilter,
    dotsPaint: dotsPaint,
    frontsPaint: frontsPaint,
    climateColour: climateColour,
    addLayers: addLayers,
    showDay: showDay,
    showOutlines: showOutlines,
    snapshotFilter: snapshotFilter,
    showHour: showHour,
    isHourly: isHourly,
    hideBasemapLabels: hideBasemapLabels,
    setFade: setFade,
    setRegions: setRegions,
    FADE_KEY: FADE_KEY,
    REGIONS_KEY: REGIONS_KEY,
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
