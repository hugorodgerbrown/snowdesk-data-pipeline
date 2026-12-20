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
 *   #storm-map-layers   {dots, bounds, grid, past}: every grid point on every
 *                       day (compact since SNOW-1711: each position once,
 *                       then per day `[i, cm, band, rain]` rows, which
 *                       expandDots turns into a feature per point and
 *                       day), the box round the points and
 *                       the past days (SNOW-1698), as YYYY-MM-DD.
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
 * borders, always drawn; the air-change wash (SNOW-1708), empty until
 * storm_air.js fills it; the dots, filtered to the shown day, and the
 * day's rain rings over them (SNOW-1697); the timeline's hour of dots
 * (SNOW-1693) and its rain rings, hidden until used; the selected dot
 * (SNOW-1709), empty until a dot is tapped; the climate bands'
 * names, in each band's colour on a white halo, above
 * the dots so a dense grid does not cut them up. The storm regions'
 * outlines and names were taken off (Hugo, 20 Dec 2026: "not useful"), and
 * so were the fronts and the timeline's 6-hour warm/cold wash (Hugo, 20 Dec
 * 2026: the front study, SNOW-1675, found the 6-hour 850 hPa change mostly
 * follows the day/night cycle).
 * The winter style's country and boundary labels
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
 * covers the dot. The ring is thin and faint (RING.width, RING.opacity) with
 * no dark edge, so rain reads as a halo, quieter than the snow dot (Hugo,
 * 20 Dec 2026: the rings were far too prominent). The day's ring layer
 * (`storm-rain-ring`) filters on the day and `rain`; the hour's
 * (`storm-rain-ring-hour`) on `rain` alone, over the hour's dots. Each shows
 * and hides with its dots: showHour shows the hour's and hides the day's,
 * showDay the reverse.
 *
 * ## The air-change wash (SNOW-1708)
 *
 * A blurred circle per grid point, red where the air at 1,500 m is warmer
 * than the same hour yesterday and blue where colder, its opacity its
 * `strength` of AIR.maxOpacity. This module only draws it: `setAir(map,
 * collection)` sets its points, which storm_air.js builds from air.json for
 * the hour shown, and records them, so a style reload draws them again.
 * Its switch is the "air" group of LAYER_GROUPS, kept with the others.
 *
 * ## A selected dot (SNOW-1709)
 *
 * storm_point.js opens the point sheet on a tap on a dot and calls
 * `selectPoint(map, feature)`: the dot is drawn again on the
 * `storm-point-selected` layer, lit and ringed in text-1, and every dot
 * and rain ring layer fades to SELECTION_FADE of its own opacity
 * (`selectionPaint`). `selectPoint(map, null)` empties the layer and
 * restores them; the camera stays put. The selection is recorded, so a
 * style reload draws it again. `hourDots(map)` hands storm_point.js the
 * hour's dots showHour last drew, for the sheet's snowfall.
 *
 * For the sheet's leader line (sheet_leader.js), init publishes
 * `window.pwaMapProjection`, the shape map.js publishes on the main map:
 * `project([lon, lat])` → viewport px, and `onChange(fn)` → called on
 * every camera move and resize, returning an unbind.
 *
 * ## A day switch
 *
 * `storm_days.js` owns the day tabs, the URL and the wind line and arrows.
 * When it shows a day it sets the root's `data-shown-day` and dispatches
 * DAY_EVENT on it; this module sets the dots' filter to that day.
 * The camera is left alone. Before the style has loaded, the style.load
 * handler reads `data-shown-day` itself.
 *
 * ## Hour by hour (SNOW-1693)
 *
 * The page opens in daily mode, as above. Once the timeline
 * (`storm_timeline.js`) is used, `showHour(map, hour)` puts the map in hourly
 * mode: the hour's dots go in the `storm-dots-hour` source, drawn as the
 * daily dots are, and the daily dots are hidden. In hourly mode DAY_EVENT
 * changes nothing on the map, so a day change never brings back the daily
 * dots. The
 * mode and hour are applied again after a style reload.
 *
 * ## A past day leaves the hours (SNOW-1698)
 *
 * The run's hours never reach the days before it, so DAY_EVENT for a day
 * in the layers' `past` list leaves hourly mode (`leaveHours`): the map's
 * HOURLY entry is deleted, the hour's dots and rings hidden, the day's dots
 * and rings shown and `showDay` applied, so the dots and rings are that
 * day's. A style reload
 * then has no hour to replay. Back on a forecast day the map stays daily
 * until the timeline's next scrub or Play calls showHour again.
 * storm_days.js dispatches DAY_EVENT just before `storm-days:shown` on
 * every path a reader takes to a day (a tab, a table heading, Back).
 *
 * ## Drawn once the style is in, not the tiles
 *
 * The layers go on at `style.load`, as soon as the winter style is parsed.
 * MapLibre's `load` waits for every tile in view, so the dots waited on
 * the basemap and, with one tile stalled, never came.
 *
 * ## Moving the map
 *
 * Drag to pan, scroll or pinch to zoom; no zoom buttons (Hugo, 20 Dec 2026).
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
 *   DAY_EVENT, LAYERS, DOT, RING, AIR, FIT_PADDING, HIDDEN_BASEMAP_LABELS, FADE_KEY, REGIONS_KEY,
 *   LAYER_GROUPS, LAYERS_KEY, SELECTION_FADE
 *   readJson(doc, id)            → the parsed json_script payload, or null
 *   readColours(surface)         → the paint colours, off the light surface
 *   expandDots(compact)          → the page's compact dots as GeoJSON
 *   dayFilter(day)               → the dots layer's filter for a day
 *   dotsPaint(colours)           → the dots layer's paint
 *   ringFilter(day)              → the day's rain ring layers' filter: day and `rain`
 *   ringPaint(colours)           → a rain ring layer's paint
 *   climateColour(colours)       → a climate band's colour, by its `band`
 *   addLayers(map, layers, borders, colours, day, climate) → adds them all
 *   showDay(map, day)            → filters the dots to a day
 *   showHour(map, hour)          → hourly mode: the hour's dots
 *   airPaint(colours)            → the air-change wash's paint
 *   setAir(map, collection)      → sets (and records) the wash's points
 *   isHourly(map)                → whether showHour has put the map in hourly mode
 *   hourDots(map)                → the hour's dots showHour last drew, or null
 *   selectionPaint(faded)        → each dot layer's opacities, faded or not
 *   selectedPaint(colours)       → the selected dot's paint
 *   selectPoint(map, feature)    → lights one dot and fades the rest; null restores
 *   leaveHours(map, day)         → daily mode again, on a past day: HOURLY cleared, showDay
 *   hideBasemapLabels(map)       → hides the country and boundary labels
 *   setFade(map, percent)        → lays or sets the white veil over the tiles
 *   setRegions(map, percent)     → sets the climate bands' strength
 *   setGroup(map, group, on)     → shows or hides one "Show" switch's layers
 *   frameFor(bounds, phone)      → the map's opening frame: Switzerland on a phone
 *   mapOptions(container, style, bounds, grid) → the Map constructor's options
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
    ringHour: 'storm-rain-ring-hour',
    border: 'storm-border',
    air: 'storm-air',
    climate: 'storm-climate-bands',
    climateFill: 'storm-climate-fill',
    climateLine: 'storm-climate-line',
    climateLabel: 'storm-climate-label',
    fade: 'storm-fade',
    selected: 'storm-point-selected',
  });

  /**
   * How strongly the other dots show while one is selected (AGENTS.md
   * rule 8): route_drawing_core.js's SELECTION_FADE, which is not on this
   * page.
   */
  var SELECTION_FADE = 0.3;

  /** Where the map fade slider's setting is kept, as a percentage. */
  var FADE_KEY = 'snowdesk:storm-map-fade';

  /**
   * Where the regions slider's setting is kept: the climate bands' strength,
   * as a percentage of CLIMATE's full fill, line and name opacity.
   */
  var REGIONS_KEY = 'snowdesk:storm-map-regions';

  /**
   * The layers each "Show" switch under the map turns on and off (Hugo,
   * 20 Dec 2026: switches for both kinds of region, so the page's
   * look can be tuned). A switch hides its layers; it never changes their
   * filters or paint, so the Regions slider and the hours carry on beneath.
   */
  var LAYER_GROUPS = Object.freeze({
    eaws: Object.freeze([LAYERS.border]),
    alpine: Object.freeze([LAYERS.climateFill, LAYERS.climateLine, LAYERS.climateLabel]),
    air: Object.freeze([LAYERS.air]),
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
  // A phone opens on Switzerland, not the whole grid: the Alps from Nice to
  // Vienna left every dot too small to tap (Hugo, 20 Dec 2026). The rest of
  // the grid is a pan away. `[[w, s], [e, n]]`.
  var SWITZERLAND = [[5.96, 45.82], [10.49, 47.81]];
  // Tailwind's sm breakpoint (40rem): under it the page is a phone's.
  var PHONE_QUERY = '(max-width: 39.99rem)';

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
    'air-warm': '#dc2626',
    'air-cold': '#1d4ed8',
    'climate-north': '#0f766e',
    'climate-inner': '#b45309',
    'climate-south': '#7a5c7e',
    'text-1': '#1a1916',
    'text-3': '#6e6b65',
  });

  /** The ring round a snow dot and the names' halo. */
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
   * white ring and the rain ring, and the rain ring's width; then its
   * opacity. Thin and faint, so rain is quieter than snow (Hugo, 20 Dec 2026).
   */
  var RING = Object.freeze({
    gap: [0.8, 1.2, 1.6],
    width: [0.4, 0.6, 0.8],
    opacity: 0.3,
  });

  /**
   * The air-change wash's look: a blurred circle per point, its radius in px
   * at each DOT zoom stop (wide enough that neighbours merge into a wash),
   * its blur and its opacity at full strength, faint so the dots lead.
   */
  var AIR = Object.freeze({
    radius: [14, 26, 60],
    blur: 1,
    maxOpacity: 0.35,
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

  /** The climate bands, as map_layers.climate_bands names them; each a climate-* token. */
  var CLIMATE_BANDS = ['north', 'inner', 'south'];

  /**
   * A climate band's fill opacity, its line's width, in px, and opacity, and
   * its name's size and spacing: faint enough that the dots on top still
   * lead.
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

  /**
   * Rebuild the dots' GeoJSON from #storm-map-layers' compact `dots`
   * (SNOW-1711): `{points: [[lon, lat], …], days: {day: [[i, cm, band,
   * rain], …]}}`. One Point feature per row, day by day and in row order
   * (snowier last), with `day`, `band`, `cm` and `rain` properties, as the
   * page carried them before. A FeatureCollection passes through as it is.
   *
   * @param {any} compact The page's `dots`.
   * @returns {{type: string, features: Array<any>}} The collection; empty
   *     for anything else.
   */
  function expandDots(compact) {
    if (compact && compact.type === 'FeatureCollection') return compact;
    if (!compact || !compact.points || !compact.days) return emptyCollection();
    var points = compact.points;
    /** @type {Array<any>} */
    var features = [];
    Object.keys(compact.days).forEach(function (day) {
      compact.days[day].forEach(function (/** @type {Array<any>} */ row) {
        features.push({
          type: 'Feature',
          geometry: { type: 'Point', coordinates: points[row[0]] },
          properties: { day: day, band: row[2], cm: row[1], rain: !!row[3] },
        });
      });
    });
    return { type: 'FeatureCollection', features: features };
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
   * The air-change wash's paint: a wide blurred circle per point, red where
   * `warm`, else blue, its opacity its `strength` (0 to 1) of AIR.maxOpacity.
   *
   * @param {Object<string, string>} colours From readColours.
   * @returns {Object<string, any>} The paint properties.
   */
  function airPaint(colours) {
    return {
      'circle-color': ['case', ['get', 'warm'], colours['air-warm'], colours['air-cold']],
      'circle-radius': byZoom(AIR.radius),
      'circle-blur': AIR.blur,
      'circle-opacity': ['*', AIR.maxOpacity, ['min', 1, ['max', 0, ['get', 'strength']]]],
      'circle-stroke-width': 0,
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
   * A rain ring layer's paint: a hollow, faint circle stroked in rain.
   *
   * @param {Object<string, string>} colours From readColours.
   * @returns {Object<string, any>} The paint properties.
   */
  function ringPaint(colours) {
    return {
      'circle-radius': byZoom(ringRadii()),
      'circle-opacity': 0,
      'circle-stroke-color': colours.rain,
      'circle-stroke-opacity': RING.opacity,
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
   * Add a dots source's rain ring layer.
   *
   * @param {any} map The MapLibre map.
   * @param {string} source The dots source.
   * @param {string} ringId The ring layer's id.
   * @param {Array<any>} filter Which dots to ring.
   * @param {Object<string, string>} colours From readColours.
   * @param {boolean} hidden Whether the pair starts hidden.
   */
  function addRings(map, source, ringId, filter, colours, hidden) {
    map.addLayer({
      id: ringId,
      type: 'circle',
      source: source,
      filter: filter,
      layout: hidden ? { visibility: 'none' } : {},
      paint: ringPaint(colours),
    });
  }

  /**
   * Show one ring layer and hide the other, if they exist.
   *
   * @param {any} map The MapLibre map.
   * @param {boolean} hourly Whether the hour's rings show (else the day's).
   */
  function switchRings(map, hourly) {
    var shown = hourly ? 'visible' : 'none';
    var hidden = hourly ? 'none' : 'visible';
    if (map.getLayer(LAYERS.ringHour)) map.setLayoutProperty(LAYERS.ringHour, 'visibility', shown);
    if (map.getLayer(LAYERS.ring)) map.setLayoutProperty(LAYERS.ring, 'visibility', hidden);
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
      map.setFilter(LAYERS.ring, ringFilter(day));
    }
    switchRings(map, false);
  }

  /**
   * Each map's hourly state, once showHour has put it in hourly mode: the
   * hour's dots.
   *
   * @type {WeakMap<object, {hour: any}>}
   */
  var HOURLY = new WeakMap();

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
   * Hourly mode: draw one hour's dots and rain rings in place of the day's.
   * Kept for the style.load handler, so before the layers exist it only
   * records the hour.
   *
   * @param {any} map The MapLibre map.
   * @param {any} hour The hour's dots, a FeatureCollection of points with
   *     `band`, `cm` and `rain`, snowier last.
   */
  function showHour(map, hour) {
    HOURLY.set(map, { hour: hour });
    if (!map.getLayer(LAYERS.dotsHour)) return;
    map.getSource(LAYERS.dotsHour).setData(hour);
    map.setLayoutProperty(LAYERS.dots, 'visibility', 'none');
    map.setLayoutProperty(LAYERS.dotsHour, 'visibility', 'visible');
    switchRings(map, true);
  }

  /**
   * Each map's air-change wash, as last set, for the style.load handler.
   *
   * @type {WeakMap<object, any>}
   */
  var AIR_SHOWN = new WeakMap();

  /**
   * Set the air-change wash's points and record them. Before the layer
   * exists it only records them; addLayers draws them once it does.
   *
   * @param {any} map The MapLibre map.
   * @param {any} collection A FeatureCollection of points with `warm` and
   *     `strength`; an empty one clears the wash.
   */
  function setAir(map, collection) {
    var data = collection || emptyCollection();
    AIR_SHOWN.set(map, data);
    var source = map.getSource && map.getSource(LAYERS.air);
    if (source) source.setData(data);
  }

  /**
   * The hour's dots showHour last drew, while the map is in hourly mode.
   *
   * @param {any} map The MapLibre map.
   * @returns {?any} A FeatureCollection, or null in daily mode.
   */
  function hourDots(map) {
    var hourly = HOURLY.get(map);
    return hourly ? hourly.hour : null;
  }

  /**
   * Each dot layer's opacities, with a dot selected or not (AGENTS.md
   * rule 8): faded, each is SELECTION_FADE of its own, so the selected dot,
   * drawn again above them, is the one at full strength.
   *
   * @param {boolean} faded Whether a dot is selected.
   * @returns {Object<string, Object<string, any>>} By layer id, each
   *     paint property's value.
   */
  function selectionPaint(faded) {
    var dry = ['==', ['get', 'band'], 'snow-dry'];
    var dot = ['case', dry, DOT.dryOpacity, 1];
    var dots = {
      'circle-opacity': faded ? ['*', SELECTION_FADE, dot] : dot,
      'circle-stroke-opacity': faded ? SELECTION_FADE : 1,
    };
    var ring = { 'circle-stroke-opacity': faded ? RING.opacity * SELECTION_FADE : RING.opacity };
    /** @type {Object<string, Object<string, any>>} */
    var paint = {};
    paint[LAYERS.dots] = dots;
    paint[LAYERS.dotsHour] = dots;
    paint[LAYERS.ring] = ring;
    paint[LAYERS.ringHour] = ring;
    return paint;
  }

  /**
   * The selected dot's paint: its band's colour at full strength, a little
   * larger than a dot, ringed in text-1.
   *
   * @param {Object<string, string>} colours From readColours.
   * @returns {Object<string, any>} The paint properties.
   */
  function selectedPaint(colours) {
    var paint = dotsPaint(colours);
    return {
      'circle-color': paint['circle-color'],
      'circle-radius': byZoom(
        DOT.radius.map(function (radius) {
          return radius + 2;
        }),
      ),
      'circle-opacity': 1,
      'circle-stroke-color': colours['text-1'],
      'circle-stroke-width': 2.5,
    };
  }

  /**
   * Each map's selected dot, as last set, for the style.load handler.
   *
   * @type {WeakMap<object, any>}
   */
  var SELECTED = new WeakMap();

  /**
   * Fade or restore every dot and rain ring layer there is.
   *
   * @param {any} map The MapLibre map.
   * @param {boolean} faded Whether a dot is selected.
   */
  function applySelectionPaint(map, faded) {
    var paint = selectionPaint(faded);
    Object.keys(paint).forEach(function (id) {
      if (!map.getLayer(id)) return;
      Object.keys(paint[id]).forEach(function (name) {
        map.setPaintProperty(id, name, paint[id][name]);
      });
    });
  }

  /**
   * Light one dot and fade the rest, or, with none, restore every dot.
   * Recorded, so addLayers draws it again after a style reload. The camera
   * is left alone.
   *
   * @param {any} map The MapLibre map.
   * @param {?any} feature The tapped dot's feature (a Point with `band`),
   *     or null to clear the selection.
   */
  function selectPoint(map, feature) {
    if (feature) SELECTED.set(map, feature);
    else SELECTED.delete(map);
    var source = map.getSource && map.getSource(LAYERS.selected);
    if (source) {
      source.setData(
        feature ? { type: 'FeatureCollection', features: [feature] } : emptyCollection(),
      );
    }
    applySelectionPaint(map, Boolean(feature));
  }

  /**
   * Leave hourly mode for a day the hours do not reach, a past day
   * (SNOW-1698): forget the hour, so a style reload does not replay it,
   * show the day's dots in place of the hour's and filter everything to
   * the day (showDay also switches the rings). Before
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
   * Add every source and layer: the climate bands, the borders, the
   * air-change wash, the dots
   * and their rain rings, the hour's dots and theirs and the bands' names.
   * Nothing if the dots are already there.
   *
   * @param {any} map The MapLibre map.
   * @param {{dots: any}} layers From #storm-map-layers.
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
    // The air-change wash (SNOW-1708), under the dots: what storm_air.js
    // last set, or nothing yet.
    map.addSource(LAYERS.air, {
      type: 'geojson',
      data: AIR_SHOWN.get(map) || emptyCollection(),
    });
    map.addLayer({
      id: LAYERS.air,
      type: 'circle',
      source: LAYERS.air,
      paint: airPaint(colours),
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
      LAYERS.ringHour,
      RAINING.slice(),
      colours,
      true,
    );
    // The selected dot (SNOW-1709), over every dot and ring: what
    // selectPoint last set, or nothing yet.
    var selected = SELECTED.get(map);
    map.addSource(LAYERS.selected, {
      type: 'geojson',
      data: selected ? { type: 'FeatureCollection', features: [selected] } : emptyCollection(),
    });
    map.addLayer({
      id: LAYERS.selected,
      type: 'circle',
      source: LAYERS.selected,
      paint: selectedPaint(colours),
    });
    if (selected) applySelectionPaint(map, true);
    addClimateLabels(map, colours);
  }

  /**
   * The map's opening frame, and the frame its reset roundel returns to.
   *
   * @param {Array<Array<number>>} bounds Every point's box, `[[w, s], [e, n]]`.
   * @param {boolean} phone Whether the page is a phone's.
   * @returns {Array<Array<number>>} Switzerland on a phone, else `bounds`.
   */
  function frameFor(bounds, phone) {
    return phone ? SWITZERLAND : bounds;
  }

  /**
   * Whether the page is a phone's (under Tailwind's sm breakpoint).
   *
   * @param {Document} doc
   * @returns {boolean}
   */
  function isPhone(doc) {
    var view = doc.defaultView;
    return !!(view && typeof view.matchMedia === 'function' && view.matchMedia(PHONE_QUERY).matches);
  }

  /**
   * The Map constructor's options: framed on the points, held inside the
   * storm grid's box (everything the page draws, wind included, lies in it;
   * Hugo, 20 Dec 2026), no rotation or pitch, compact credits.
   *
   * @param {HTMLElement} container The element MapLibre draws into.
   * @param {string} style The winter style's URL.
   * @param {Array<Array<number>>} bounds `[[w, s], [e, n]]`.
   * @param {?Array<Array<number>>} [grid] The storm grid's box, `[[w, s], [e, n]]`.
   * @returns {Object<string, any>} The options.
   */
  function mapOptions(container, style, bounds, grid) {
    return {
      container: container,
      style: style,
      bounds: bounds,
      maxBounds: grid || undefined,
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
    layers.dots = expandDots(layers.dots);
    var style = root.getAttribute('data-style-url') || '';
    var bounds = layers.bounds;
    var borders = readJson(doc, 'storm-map-borders');
    var climate = readJson(doc, 'storm-map-climate-bands');

    var frame = frameFor(bounds, isPhone(doc));
    var map = new maplibre.Map(mapOptions(canvas, style, frame, layers.grid));
    var explorer = /** @type {any} */ (self).pwaExplorerCore;
    if (explorer) explorer.collapseAttribution(map);
    if (map.touchZoomRotate) map.touchZoomRotate.disableRotation();
    if (map.keyboard) map.keyboard.disableRotation();
    // No zoom buttons: pinch, scroll or double-tap zooms (Hugo, 20 Dec 2026).
    // The winter style past the Swiss border, as in the GPX Explorer.
    var attach = /** @type {any} */ (self).pwaBeyondSwitzerlandAttach;
    if (typeof attach === 'function') attach(map, root);

    var shown = /** @type {HTMLElement} */ (root);
    var fade = /** @type {?HTMLInputElement} */ (doc.querySelector('[data-storm-map-fade]'));
    var regions = /** @type {?HTMLInputElement} */ (
      doc.querySelector('[data-storm-map-regions]')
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
      addLayers(
        map,
        layers,
        borders,
        readColours(surface),
        shown.getAttribute('data-shown-day'),
        climate,
      );
      var hourly = HOURLY.get(map);
      if (hourly) showHour(map, hourly.hour);
      if (fade) setFade(map, 100 - Number(fade.value));
      if (regions) setRegions(map, Number(regions.value));
      switches.forEach(function (each) {
        setGroup(map, each.group, each.input.checked);
      });
    });
    // The Map slider runs faded (left) to strong (right), like the others
    // (Hugo, 20 Dec 2026): its value is the map's strength, and the veil is
    // 100 minus it. FADE_KEY still keeps the veil, so a kept setting carries over.
    if (fade) {
      var kept = storedFade();
      if (kept !== null) fade.value = String(100 - kept);
      fade.addEventListener('input', function () {
        var input = /** @type {HTMLInputElement} */ (fade);
        var veil = 100 - Number(input.value);
        setFade(map, veil);
        storeFade(veil);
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
      // In hourly mode the timeline owns the dots.
      else if (!isHourly(map)) showDay(map, day);
    });
    // For the browser test (tests/e2e/test_storm_map.py) and the console.
    self.pwaStormMap = map;
    // The point sheet's leader (sheet_leader.js, SNOW-1709) asks where a
    // place is on screen, as it does of map.js on the main map.
    /** @type {any} */ (self).pwaMapProjection = Object.freeze({
      /**
       * @param {Array<number>} lngLat [lng, lat].
       * @returns {?{x: number, y: number}} Viewport px.
       */
      project: function (lngLat) {
        if (!Array.isArray(lngLat)) return null;
        var px = map.project(lngLat);
        var rect = map.getContainer().getBoundingClientRect();
        return px ? { x: rect.left + px.x, y: rect.top + px.y } : null;
      },
      /**
       * @param {function(): void} fn Called on every camera move and resize.
       * @returns {function(): void} Removes the listeners.
       */
      onChange: function (fn) {
        map.on('move', fn);
        map.on('resize', fn);
        return function () {
          map.off('move', fn);
          map.off('resize', fn);
        };
      },
    });
    var reset = doc.querySelector('[data-storm-map-reset]');
    if (reset) {
      reset.addEventListener('click', function () {
        map.fitBounds(frame, { padding: FIT_PADDING });
      });
    }
    return map;
  }

  self.pwaStormMapCore = Object.freeze({
    DAY_EVENT: DAY_EVENT,
    LAYERS: LAYERS,
    DOT: DOT,
    RING: RING,
    AIR: AIR,
    FIT_PADDING: FIT_PADDING,
    SWITZERLAND: SWITZERLAND,
    PHONE_QUERY: PHONE_QUERY,
    frameFor: frameFor,
    HIDDEN_BASEMAP_LABELS: HIDDEN_BASEMAP_LABELS,
    readJson: readJson,
    readColours: readColours,
    dayFilter: dayFilter,
    expandDots: expandDots,
    dotsPaint: dotsPaint,
    ringFilter: ringFilter,
    ringPaint: ringPaint,
    climateColour: climateColour,
    addLayers: addLayers,
    showDay: showDay,
    showHour: showHour,
    airPaint: airPaint,
    setAir: setAir,
    isHourly: isHourly,
    leaveHours: leaveHours,
    hideBasemapLabels: hideBasemapLabels,
    setFade: setFade,
    setRegions: setRegions,
    FADE_KEY: FADE_KEY,
    REGIONS_KEY: REGIONS_KEY,
    LAYER_GROUPS: LAYER_GROUPS,
    LAYERS_KEY: LAYERS_KEY,
    SELECTION_FADE: SELECTION_FADE,
    hourDots: hourDots,
    selectionPaint: selectionPaint,
    selectedPaint: selectedPaint,
    selectPoint: selectPoint,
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
