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
 *   #storm-map-layers   {dots, outlines, fronts, bounds, past}: every grid point
 *                       on every day (a feature per point and day, with its
 *                       `day`, `band` and `rain`), the storm regions' outlines and
 *                       their label points (a pair per region and storm day,
 *                       with its `day`), the fronts (a line per 6-hour
 *                       snapshot, with its `day`, `kind` and `opacity`;
 *                       Beta), the box round the points and the past
 *                       days (SNOW-1698), as YYYY-MM-DD.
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
 * borders, always drawn; the timeline's wash (SNOW-1696, Beta), hidden
 * until used; the dots, filtered to the
 * shown day, and the day's rain rings over them (SNOW-1697); the timeline's
 * hour of dots (SNOW-1693) and its rain rings, hidden until used; the fronts (SNOW-1676, Beta), each snapshot a line on a white
 * casing, red warm, blue cold, purple occluded, the day's later snapshots
 * stronger, filtered to the shown day, with cold triangles and warm
 * semicircles along a front that has a direction (SNOW-1696);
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
 * ## Rain rings (SNOW-1697)
 *
 * A dot whose `rain` is true gets a rain-blue ring: a `circle` layer on the
 * dots' own source with a transparent fill, its radius the snow dot's plus
 * its white ring plus RING.gap at every DOT zoom stop, so the ring never
 * covers the dot. Under each ring an edge layer draws the same circle one
 * pixel wider in text-1, so the ring reads on any ground. The day's ring
 * layers (`storm-rain-ring`, `storm-rain-ring-edge`) filter on the day and
 * `rain`; the hour's (`storm-rain-ring-hour`, `-hour-edge`) on `rain` alone,
 * over the hour's dots. Each pair shows and hides with its dots: showHour
 * shows the hour's and hides the day's, showDay the reverse.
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
 * ## A past day leaves the hours (SNOW-1698)
 *
 * The run's hours never reach the days before it, so DAY_EVENT for a day
 * in the layers' `past` list leaves hourly mode (`leaveHours`): the map's
 * HOURLY entry is deleted, the hour's dots, rings and wash hidden, the
 * day's dots and rings shown and `showDay` applied, so the dots, rings,
 * fronts (their symbols too) and outlines are that day's. A style reload
 * then has no hour to replay. Back on a forecast day the map stays daily
 * until the timeline's next scrub or Play calls showHour again.
 * storm_days.js dispatches DAY_EVENT just before `storm-days:shown` on
 * every path a reader takes to a day (a tab, a table heading, Back).
 *
 * ## The wash (SNOW-1696, Beta)
 *
 * `showHour`'s fourth argument is the hour's wash, a FeatureCollection of
 * points with `sign` (1 warming, -1 cooling) and `strength` (0 to 1), from
 * the 850 hPa change storm_timeline.js reads. Each is a wide blurred circle,
 * red or blue in the front-warm / front-cold colours, up to WASH.maxOpacity,
 * so neighbours run together under the dots. An hour with none clears the
 * last; daily mode hides it. Its opacity never transitions, so with reduced
 * motion (no Play) it changes only when the hour does. It is kept with the
 * hour and drawn again after a style reload.
 *
 * ## Front symbols (SNOW-1696, Beta)
 *
 * Two symbol layers on the fronts' source draw SDF icons built at runtime
 * (`frontIcon`): triangles on a cold front, semicircles on a warm one,
 * placed along the line and rotated with the map. map_layers.front_line
 * orders a line so the front moves to its left, and an icon's up is the
 * line's left, so each shape points the way the front moves. A front with
 * no direction (`oriented` false) keeps its plain line, and an occluded one
 * has none. Each symbol layer's filter is its kind and `oriented`, ANDed
 * (`symbolFilter`) with the day or snapshot the line layers show. A style
 * reload drops images, so style.load adds them again.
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
 *   DAY_EVENT, LAYERS, ICONS, WASH, DOT, RING, FIT_PADDING, HIDDEN_BASEMAP_LABELS, FADE_KEY, REGIONS_KEY,
 *   LAYER_GROUPS, LAYERS_KEY
 *   readJson(doc, id)            → the parsed json_script payload, or null
 *   readColours(surface)         → the paint colours, off the light surface
 *   dayFilter(day)               → the dots layer's filter for a day
 *   dotsPaint(colours)           → the dots layer's paint
 *   ringFilter(day)              → the day's rain ring layers' filter: day and `rain`
 *   ringPaint(colours, edge)     → a rain ring layer's paint, or its dark edge's
 *   climateColour(colours)       → a climate band's colour, by its `band`
 *   addLayers(map, layers, borders, colours, day, climate) → adds them all
 *   outlineFilter(kind, day)     → an outline or label layer's filter for a day
 *   frontsPaint(colours)         → the front line layer's paint
 *   symbolFilter(kind, current)  → a front symbol layer's filter: kind, oriented, current
 *   frontIcon(kind)              → a front symbol's SDF pixels {width, height, data}
 *   addIcons(map)                → registers both front icons, unless already in
 *   washPaint(colours)           → the wash layer's paint
 *   showDay(map, day)            → filters the dots, fronts and outlines to a day
 *   showOutlines(map, day)       → filters the outlines and labels alone to a day
 *   snapshotFilter(at)           → a front layer's filter for one snapshot
 *   showHour(map, hour, snapshotAt, wash) → hourly mode: the hour's dots, snapshot and wash
 *   isHourly(map)                → whether showHour has put the map in hourly mode
 *   leaveHours(map, day)         → daily mode again, on a past day: HOURLY cleared, showDay
 *   hideBasemapLabels(map)       → hides the country and boundary labels
 *   setFade(map, percent)        → lays or sets the white veil over the tiles
 *   setRegions(map, percent)     → sets the climate bands' strength
 *   setGroup(map, group, on)     → shows or hides one "Show" switch's layers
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
    ring: 'storm-rain-ring',
    ringEdge: 'storm-rain-ring-edge',
    ringHour: 'storm-rain-ring-hour',
    ringHourEdge: 'storm-rain-ring-hour-edge',
    fronts: 'storm-fronts',
    frontCasing: 'storm-front-casing',
    front: 'storm-front',
    frontCold: 'storm-front-cold-symbols',
    frontWarm: 'storm-front-warm-symbols',
    wash: 'storm-wash',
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

  /**
   * The layers each "Show" switch under the map turns on and off (Hugo,
   * 20 Dec 2026: switches for fronts and both kinds of region, so the page's
   * look can be tuned). A switch hides its layers; it never changes their
   * filters or paint, so the Regions slider and the hours carry on beneath.
   */
  var LAYER_GROUPS = Object.freeze({
    fronts: Object.freeze([LAYERS.frontCasing, LAYERS.front, LAYERS.frontCold, LAYERS.frontWarm]),
    eaws: Object.freeze([LAYERS.border]),
    alpine: Object.freeze([LAYERS.climateFill, LAYERS.climateLine, LAYERS.climateLabel]),
  });

  /** Where the "Show" switches' settings are kept: {group: boolean}. */
  var LAYERS_KEY = 'snowdesk:storm-map-layers';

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
    rain: '#0891b2',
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
   * The rain ring, in px at each DOT zoom stop: the gap between a snow dot's
   * white ring and the rain ring, the rain ring's width, and how much wider
   * its dark edge is drawn beneath it.
   */
  var RING = Object.freeze({
    gap: [0.8, 1.2, 1.6],
    width: [0.9, 1.3, 1.8],
    edge: 1,
  });

  /** The ring layers' filter part: the dots where it rains. */
  var RAINING = Object.freeze(['==', ['get', 'rain'], true]);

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

  /** Each symbolled front kind's icon name: triangles cold, semicircles warm. */
  var ICONS = Object.freeze({ cold: 'storm-front-triangle', warm: 'storm-front-semicircle' });

  /** The symbolled kinds and their layer ids. */
  var SYMBOL_LAYERS = Object.freeze({ cold: LAYERS.frontCold, warm: LAYERS.frontWarm });

  /**
   * A front icon's geometry, in image pixels at ICON.pixelRatio: the
   * triangle's base and height, the semicircle's radius, the room left for
   * the halo above and beside the shape, and the SDF's reach: MapLibre reads
   * an icon's edge at alpha 192 and 32 less per pixel outward, as its glyphs.
   */
  var ICON = Object.freeze({
    pixelRatio: 2,
    triangleBase: 20,
    triangleHeight: 14,
    radius: 10,
    buffer: 6,
    sdfRadius: 8,
    sdfCutoff: 0.25,
    spacing: 28,
    halo: 1,
  });

  /**
   * The wash's look: a blurred circle per point, its radius in px at zoom 5
   * and 10 growing by powers of two as the 10 km grid does on screen, so
   * neighbours overlap, and its opacity at full strength, kept faint so the
   * dots on top still lead.
   */
  var WASH = Object.freeze({
    zooms: [5, 10],
    radius: [4, 128],
    blur: 1,
    maxOpacity: 0.35,
  });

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
   * The rain ring's radius at each DOT zoom stop: past the snow dot and its
   * white ring by RING.gap, so its transparent centre never covers either.
   *
   * @returns {Array<number>} One radius per DOT zoom stop, in px.
   */
  function ringRadii() {
    return DOT.zooms.map(function (_zoom, index) {
      return DOT.radius[index] + DOT.stroke[index] + RING.gap[index];
    });
  }

  /**
   * A rain ring layer's paint: a hollow circle stroked in rain, or its edge
   * one pixel wider in text-1 beneath it.
   *
   * @param {Object<string, string>} colours From readColours.
   * @param {boolean} edge Whether this is the dark edge under the ring.
   * @returns {Object<string, any>} The paint properties.
   */
  function ringPaint(colours, edge) {
    var grow = edge ? RING.edge : 0;
    return {
      'circle-radius': byZoom(
        ringRadii().map(function (radius) {
          return radius + grow;
        }),
      ),
      'circle-opacity': 0,
      'circle-stroke-color': edge ? colours['text-1'] : colours.rain,
      'circle-stroke-width': byZoom(RING.width),
    };
  }

  /**
   * The day's ring layers' filter: the shown day's raining dots.
   *
   * @param {string} day The day, as YYYY-MM-DD.
   * @returns {Array<any>} A MapLibre filter expression.
   */
  function ringFilter(day) {
    return ['all', dayFilter(day), RAINING];
  }

  /**
   * Add a dots source's rain ring: its dark edge, then the ring above it.
   *
   * @param {any} map The MapLibre map.
   * @param {string} source The dots source.
   * @param {string} edgeId The edge layer's id.
   * @param {string} ringId The ring layer's id.
   * @param {Array<any>} filter Which dots to ring.
   * @param {Object<string, string>} colours From readColours.
   * @param {boolean} hidden Whether the pair starts hidden.
   */
  function addRings(map, source, edgeId, ringId, filter, colours, hidden) {
    [
      [edgeId, true],
      [ringId, false],
    ].forEach(function (pair) {
      map.addLayer({
        id: pair[0],
        type: 'circle',
        source: source,
        filter: filter,
        layout: hidden ? { visibility: 'none' } : {},
        paint: ringPaint(colours, /** @type {boolean} */ (pair[1])),
      });
    });
  }

  /**
   * Show one ring pair and hide the other, if they exist.
   *
   * @param {any} map The MapLibre map.
   * @param {boolean} hourly Whether the hour's rings show (else the day's).
   */
  function switchRings(map, hourly) {
    var shown = hourly ? 'visible' : 'none';
    var hidden = hourly ? 'none' : 'visible';
    [LAYERS.ringHourEdge, LAYERS.ringHour].forEach(function (id) {
      if (map.getLayer(id)) map.setLayoutProperty(id, 'visibility', shown);
    });
    [LAYERS.ringEdge, LAYERS.ring].forEach(function (id) {
      if (map.getLayer(id)) map.setLayoutProperty(id, 'visibility', hidden);
    });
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
   * A front symbol layer's filter: its kind, a front with a direction, and
   * the day or snapshot the line layers show. Every setFilter on a symbol
   * layer goes through here, so the fixed part is never dropped.
   *
   * @param {string} kind `cold` or `warm`.
   * @param {Array<any>} current The day's or snapshot's filter.
   * @returns {Array<any>} The MapLibre filter expression.
   */
  function symbolFilter(kind, current) {
    return ['all', ['==', ['get', 'kind'], kind], ['==', ['get', 'oriented'], true], current];
  }

  /**
   * Set every front layer's filter: the lines to `current`, the symbols to
   * their kind and direction as well.
   *
   * @param {any} map The MapLibre map.
   * @param {Array<any>} current The day's or snapshot's filter.
   */
  function filterFronts(map, current) {
    map.setFilter(LAYERS.frontCasing, current);
    map.setFilter(LAYERS.front, current);
    Object.keys(SYMBOL_LAYERS).forEach(function (kind) {
      var id = SYMBOL_LAYERS[/** @type {keyof typeof SYMBOL_LAYERS} */ (kind)];
      if (map.getLayer(id)) map.setFilter(id, symbolFilter(kind, current));
    });
  }

  /**
   * One pixel's SDF alpha for a signed distance from a shape's edge.
   *
   * @param {number} distance In image pixels, positive outside.
   * @returns {number} 0 to 255.
   */
  function sdfAlpha(distance) {
    var value = 255 * (1 - (distance / ICON.sdfRadius + ICON.sdfCutoff));
    return Math.max(0, Math.min(255, Math.round(value)));
  }

  /**
   * A front symbol's pixels, as an SDF: a triangle (cold) or a semicircle
   * (warm), pointing up, its base on the image's bottom edge, centred
   * across, with room for the halo above and beside it. Pure.
   *
   * @param {string} kind `cold` or `warm`.
   * @returns {{width: number, height: number, data: Uint8Array}} RGBA pixels.
   */
  function frontIcon(kind) {
    var triangle = kind === 'cold';
    var shapeWidth = triangle ? ICON.triangleBase : ICON.radius * 2;
    var shapeHeight = triangle ? ICON.triangleHeight : ICON.radius;
    var width = shapeWidth + ICON.buffer * 2;
    var height = shapeHeight + ICON.buffer;
    var centre = width / 2;
    // The triangle's slanted sides as half-planes: unit outward normal (nx, ny).
    var half = ICON.triangleBase / 2;
    var side = Math.hypot(half, ICON.triangleHeight);
    var nx = ICON.triangleHeight / side;
    var ny = -half / side;
    var data = new Uint8Array(width * height * 4);
    for (var y = 0; y < height; y++) {
      for (var x = 0; x < width; x++) {
        // Pixel centre, relative to the base's midpoint, y up.
        var px = x + 0.5 - centre;
        var py = height - (y + 0.5);
        var distance;
        if (triangle) {
          // Each side passes through its base corner: (±half, 0).
          var right = nx * (px - half) + -ny * py;
          var left = -nx * (px + half) + -ny * py;
          distance = Math.max(right, left);
        } else {
          distance = Math.hypot(px, py) - ICON.radius;
        }
        var at = (y * width + x) * 4;
        data[at] = 255;
        data[at + 1] = 255;
        data[at + 2] = 255;
        data[at + 3] = sdfAlpha(distance);
      }
    }
    return { width: width, height: height, data: data };
  }

  /**
   * Register both front icons as SDF images, unless the style has them.
   *
   * @param {any} map The MapLibre map.
   */
  function addIcons(map) {
    Object.keys(ICONS).forEach(function (kind) {
      var name = ICONS[/** @type {keyof typeof ICONS} */ (kind)];
      if (map.hasImage(name)) return;
      map.addImage(name, frontIcon(kind), { sdf: true, pixelRatio: ICON.pixelRatio });
    });
  }

  /**
   * A front symbol layer: its kind's icon along the line, pointing the way
   * the front moves, in the kind's colour on a white halo, at the
   * snapshot's opacity.
   *
   * @param {string} kind `cold` or `warm`.
   * @param {Object<string, string>} colours From readColours.
   * @param {Array<any>} current The day's or snapshot's filter.
   * @returns {Object<string, any>} The layer.
   */
  function symbolLayer(kind, colours, current) {
    return {
      id: SYMBOL_LAYERS[/** @type {keyof typeof SYMBOL_LAYERS} */ (kind)],
      type: 'symbol',
      source: LAYERS.fronts,
      filter: symbolFilter(kind, current),
      layout: {
        'symbol-placement': 'line',
        'symbol-spacing': ICON.spacing,
        'icon-image': ICONS[/** @type {keyof typeof ICONS} */ (kind)],
        'icon-allow-overlap': true,
        'icon-rotation-alignment': 'map',
        'icon-keep-upright': false,
        'icon-anchor': 'bottom',
      },
      paint: {
        'icon-color': colours['front-' + kind],
        'icon-halo-color': WHITE,
        'icon-halo-width': ICON.halo,
        'icon-opacity': ['get', 'opacity'],
      },
    };
  }

  /**
   * The wash layer's paint: a wide blurred circle per point, red warming
   * and blue cooling, its opacity its `strength` of WASH.maxOpacity, never
   * transitioning.
   *
   * @param {Object<string, string>} colours From readColours.
   * @returns {Object<string, any>} The paint properties.
   */
  function washPaint(colours) {
    return {
      'circle-color': ['match', ['get', 'sign'], 1, colours['front-warm'], colours['front-cold']],
      'circle-radius': [
        'interpolate',
        ['exponential', 2],
        ['zoom'],
        WASH.zooms[0],
        WASH.radius[0],
        WASH.zooms[1],
        WASH.radius[1],
      ],
      'circle-blur': WASH.blur,
      'circle-opacity': ['*', WASH.maxOpacity, ['min', 1, ['max', 0, ['get', 'strength']]]],
      'circle-opacity-transition': { duration: 0, delay: 0 },
      'circle-stroke-width': 0,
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
   * Filter the dots and their rain rings to one day, the day's rings shown
   * and the hour's hidden. Nothing before the layer exists.
   *
   * @param {any} map The MapLibre map.
   * @param {?string} day The day, as YYYY-MM-DD.
   */
  function showDay(map, day) {
    if (!day || !map.getLayer(LAYERS.dots)) return;
    map.setFilter(LAYERS.dots, dayFilter(day));
    if (map.getLayer(LAYERS.ring)) {
      map.setFilter(LAYERS.ringEdge, ringFilter(day));
      map.setFilter(LAYERS.ring, ringFilter(day));
    }
    switchRings(map, false);
    filterFronts(map, dayFilter(day));
    // The whole day has no wash.
    if (map.getLayer(LAYERS.wash)) map.setLayoutProperty(LAYERS.wash, 'visibility', 'none');
    showOutlines(map, day);
  }

  /**
   * Each map's hourly state, once showHour has put it in hourly mode: the
   * hour's dots, its front snapshot and its wash.
   *
   * @type {WeakMap<object, {hour: any, snapshotAt: ?string, wash: any}>}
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
   * Hourly mode: draw one hour's dots and rain rings in place of the day's, the fronts
   * of one snapshot and the hour's wash. Kept for the style.load handler,
   * so before the layers exist it only records the hour.
   *
   * @param {any} map The MapLibre map.
   * @param {any} hour The hour's dots, a FeatureCollection of points with
   *     `band`, `cm` and `rain`, snowier last.
   * @param {?string} snapshotAt The latest front snapshot's `at` at or
   *     before the hour, or null.
   * @param {any} [wash] The hour's wash, a FeatureCollection of points with
   *     `sign` and `strength`; none or empty clears the last hour's.
   */
  function showHour(map, hour, snapshotAt, wash) {
    HOURLY.set(map, { hour: hour, snapshotAt: snapshotAt, wash: wash || null });
    if (!map.getLayer(LAYERS.dotsHour)) return;
    map.getSource(LAYERS.dotsHour).setData(hour);
    map.setLayoutProperty(LAYERS.dots, 'visibility', 'none');
    map.setLayoutProperty(LAYERS.dotsHour, 'visibility', 'visible');
    switchRings(map, true);
    filterFronts(map, snapshotFilter(snapshotAt));
    if (map.getLayer(LAYERS.wash)) {
      map.getSource(LAYERS.wash).setData(wash || emptyCollection());
      map.setLayoutProperty(LAYERS.wash, 'visibility', 'visible');
    }
  }

  /**
   * Leave hourly mode for a day the hours do not reach, a past day
   * (SNOW-1698): forget the hour, so a style reload does not replay it,
   * show the day's dots in place of the hour's and filter everything to
   * the day (showDay also switches the rings and hides the wash). Before
   * the layers exist it only forgets the hour.
   *
   * @param {any} map The MapLibre map.
   * @param {?string} day The day, as YYYY-MM-DD.
   */
  function leaveHours(map, day) {
    HOURLY.delete(map);
    if (map.getLayer(LAYERS.dotsHour)) {
      map.setLayoutProperty(LAYERS.dotsHour, 'visibility', 'none');
      map.setLayoutProperty(LAYERS.dots, 'visibility', 'visible');
    }
    showDay(map, day);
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
   * Add every source and layer: the climate bands, the borders, the wash,
   * the dots and their rain rings, the hour's dots and theirs, the bands' names, the fronts and their symbols, the outlines
   * and their labels. Nothing if the dots are already there.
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
    // The timeline's wash (SNOW-1696), hidden until showHour fills it.
    map.addSource(LAYERS.wash, { type: 'geojson', data: emptyCollection() });
    map.addLayer({
      id: LAYERS.wash,
      type: 'circle',
      source: LAYERS.wash,
      layout: { visibility: 'none' },
      paint: washPaint(colours),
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
    // The day's rain rings (SNOW-1697), over its dots.
    addRings(
      map,
      LAYERS.dots,
      LAYERS.ringEdge,
      LAYERS.ring,
      ringFilter(day || ''),
      colours,
      false,
    );
    // The timeline's hour (SNOW-1693), hidden until showHour fills it.
    map.addSource(LAYERS.dotsHour, { type: 'geojson', data: emptyCollection() });
    map.addLayer({
      id: LAYERS.dotsHour,
      type: 'circle',
      source: LAYERS.dotsHour,
      layout: { 'circle-sort-key': ['get', 'cm'], visibility: 'none' },
      paint: dotsPaint(colours),
    });
    // The hour's rain rings, hidden with its dots until showHour.
    addRings(
      map,
      LAYERS.dotsHour,
      LAYERS.ringHourEdge,
      LAYERS.ringHour,
      RAINING.slice(),
      colours,
      true,
    );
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
    addIcons(map);
    map.addLayer(symbolLayer('cold', colours, dayFilter(day || '')));
    map.addLayer(symbolLayer('warm', colours, dayFilter(day || '')));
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
   * Show or hide one switch's layers. A layer not drawn yet is skipped: the
   * style.load handler sets it again once it exists.
   *
   * @param {any} map The MapLibre map.
   * @param {string} group A key of LAYER_GROUPS.
   * @param {boolean} on
   */
  function setGroup(map, group, on) {
    var ids = LAYER_GROUPS[/** @type {keyof typeof LAYER_GROUPS} */ (group)] || [];
    ids.forEach(function (id) {
      if (map.getLayer(id)) map.setLayoutProperty(id, 'visibility', on ? 'visible' : 'none');
    });
  }

  /**
   * The "Show" switches' kept settings, or {} when none are kept (or
   * storage is refused, or the value is not an object).
   *
   * @returns {Object<string, boolean>}
   */
  function storedGroups() {
    try {
      var raw = self.localStorage.getItem(LAYERS_KEY);
      var value = raw === null ? null : JSON.parse(raw);
      return value && typeof value === 'object' && !Array.isArray(value) ? value : {};
    } catch (error) {
      return {};
    }
  }

  /**
   * Keep one switch's setting for the next visit. Storage refused: nothing kept.
   *
   * @param {string} group
   * @param {boolean} on
   */
  function storeGroup(group, on) {
    var kept = storedGroups();
    kept[group] = on;
    try {
      self.localStorage.setItem(LAYERS_KEY, JSON.stringify(kept));
    } catch (error) {
      // Private mode or storage off: the switch lasts this visit only.
    }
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
    // Each switch is #storm-layer-<group>: includes/_switch.html takes an id,
    // not data attributes.
    /** @type {Array<{group: string, input: HTMLInputElement}>} */
    var switches = [];
    Object.keys(LAYER_GROUPS).forEach(function (group) {
      var found = /** @type {?HTMLInputElement} */ (doc.getElementById('storm-layer-' + group));
      if (found) switches.push({ group: group, input: found });
    });
    var keptGroups = storedGroups();
    switches.forEach(function (each) {
      var group = each.group;
      var input = each.input;
      if (typeof keptGroups[group] === 'boolean') input.checked = keptGroups[group];
      input.addEventListener('change', function () {
        setGroup(map, group, input.checked);
        storeGroup(group, input.checked);
      });
    });
    var surface = /** @type {Element} */ (root.closest('.map-surface-light') || root);
    map.on('styledata', function () {
      hideBasemapLabels(map);
    });
    // style.load, not load: MapLibre fires load only once every tile in view
    // is in, so on a slow link the dots, borders and fade waited on the
    // basemap and never came if a tile stalled (Hugo, 13 Dec 2026).
    map.on('style.load', function () {
      // A new style drops every image, so the front icons go in again.
      addIcons(map);
      addLayers(
        map,
        layers,
        borders,
        readColours(surface),
        shown.getAttribute('data-shown-day'),
        climate,
      );
      var hourly = HOURLY.get(map);
      if (hourly) showHour(map, hourly.hour, hourly.snapshotAt, hourly.wash);
      if (fade) setFade(map, Number(fade.value));
      if (regions) setRegions(map, Number(regions.value));
      switches.forEach(function (each) {
        setGroup(map, each.group, each.input.checked);
      });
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

    /** @type {string[]} */
    var past = Array.isArray(layers.past) ? layers.past : [];
    root.addEventListener(DAY_EVENT, function (event) {
      var detail = /** @type {CustomEvent} */ (event).detail;
      var day = detail && detail.day;
      // The hours never reach a past day: back to its whole day (SNOW-1698).
      if (day && past.indexOf(day) >= 0) leaveHours(map, day);
      // In hourly mode the timeline owns the dots and fronts.
      else if (isHourly(map)) showOutlines(map, day);
      else showDay(map, day);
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
    ICONS: ICONS,
    WASH: WASH,
    DOT: DOT,
    RING: RING,
    FIT_PADDING: FIT_PADDING,
    HIDDEN_BASEMAP_LABELS: HIDDEN_BASEMAP_LABELS,
    readJson: readJson,
    readColours: readColours,
    dayFilter: dayFilter,
    outlineFilter: outlineFilter,
    dotsPaint: dotsPaint,
    ringFilter: ringFilter,
    ringPaint: ringPaint,
    frontsPaint: frontsPaint,
    symbolFilter: symbolFilter,
    frontIcon: frontIcon,
    addIcons: addIcons,
    washPaint: washPaint,
    climateColour: climateColour,
    addLayers: addLayers,
    showDay: showDay,
    showOutlines: showOutlines,
    snapshotFilter: snapshotFilter,
    showHour: showHour,
    isHourly: isHourly,
    leaveHours: leaveHours,
    hideBasemapLabels: hideBasemapLabels,
    setFade: setFade,
    setRegions: setRegions,
    FADE_KEY: FADE_KEY,
    REGIONS_KEY: REGIONS_KEY,
    LAYER_GROUPS: LAYER_GROUPS,
    LAYERS_KEY: LAYERS_KEY,
    setGroup: setGroup,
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
