/*
 * static/js/route_drawing_core.js — how a saved route is drawn on a map,
 * shared by every map that draws one (SNOW-1212).
 *
 * The map page drew its routes from layer definitions written inline in
 * `map.js`. The trip page (`trip_map.js`) and the plan page's meeting
 * picker (`trip_meeting_picker.js`) could not reach those, so each drew a
 * route of its own: the trip page in the slope classes SNOW-1017 retired
 * below z14, the picker as one flat line. One track read three ways on
 * three maps.
 *
 * This module is the one drawing. It holds the layer definitions and the
 * zoom the drawing switches at, and the three maps build their layers from
 * it:
 *
 *   - below ROUTE_SLOPE_MINZOOM a route is drawn as its LEGS — climbs
 *     slate and dashed, descents fuchsia and solid, over a casing — with a
 *     numbered marker at each transition, a start dot and a finish flag;
 *   - from ROUTE_SLOPE_MINZOOM a sampled route's core is drawn in the
 *     slope classes instead, and its legs' cores go transparent;
 *   - a route with no drawable legs is drawn flat, in the route colour.
 *
 * The reasoning for each of those is
 * docs/decisions/legs-not-slope-classes-on-the-map.md. The geometry is
 * `route_legs_core.js`'s and the classes are `route_slope_core.js`'s; this
 * module adds only the layers that paint them.
 *
 * ## What stays with the caller
 *
 * `map.js` interleaves layers of its own between these — the route
 * cursor sits over the lines and under the marks. So the definitions
 * come back in two
 * ordered groups, `lineLayers` and `markLayers`, and the caller adds them.
 * The two trip pages have nothing to interleave and call `install`, which
 * adds the sources and both groups in one go.
 *
 * ## Colours
 *
 * Hex literals, because MapLibre paint properties cannot reference a CSS
 * custom property. Each names the token it mirrors in `src/css/main.css`.
 * The leg colours and the slope ramp are read off their own cores at call
 * time, with the same literal fallbacks `map.js` used, so a core that
 * failed to load costs its own layers and nothing else.
 *
 * ## Exports (frozen `self.pwaRouteDrawingCore`)
 *
 *   ROUTE_SLOPE_MINZOOM        — the zoom the core switches to classes
 *   TRANSITION_MINZOOM         — the numbered transitions' minzoom
 *   ENDPOINT_MINZOOM           — the start dot and finish flag's minzoom
 *   ROUTE_LINE_COLOUR          — the flat line (--color-route-line)
 *   ROUTE_CASING_COLOUR        — the casing (--color-route-line-casing)
 *   START_ICON / END_ICON      — the two end markers' image ids
 *   legCoreOpacity(base)       — a leg core's opacity expression
 *   flatFilter()               — the flat line's filter, or null
 *   sourceIds(prefix)          — the five source ids `install` adds
 *   sourceData(collection)     — the five sources' data
 *   lineLayers(options)        — the line layers, bottom to top; the lift
 *                                rides' last, when `sources.lifts` is set,
 *                                and the risk marks first, under the
 *                                casings, when `sources.risk` is
 *   markLayers(options)        — the marker layers, bottom to top
 *   ensureMarkerImages(map)    — registers the start dot and finish flag
 *   styleTextFont(style)       — a font stack the style declares
 *   install(map, collection, options) — sources and every layer
 *   PLANNED_LINE_COLOUR, RECORDED_LINE_COLOUR, LIFT_RIDE_COLOUR
 *                              — a trip's line at rest, by kind (SNOW-1731)
 *   kindLineLayers(options)    — the trip lines' layers, at rest
 *   SELECTION_FADE             — how strongly an unselected route shows
 *   SELECTION_PAINT            — the opacity properties a dimmed layer
 *                                scales, by layer type
 *   selectionPaint(layers, selection) — the opacities that light one
 *                                route and dim the rest; also the
 *                                wildlife rest zones' (rest_zones_core.js
 *                                `selectionLayers`, 2026-12-04)
 *
 * ## One route selected (Hugo, 2026-11-26)
 *
 * Selecting a route on the map lights it and dims every other route, as
 * the GPX Explorer lights a leg and dims the rest of the day. It used to
 * zoom to the route instead, which moved the map without making clear
 * which line was the one: the others stayed as bright as it. The camera
 * now stays put, and Zoom to route, in the route panel's "…" menu, is
 * the way in. `selectionPaint` answers the opacities; the map applies them.
 */

// @ts-check

(function () {
  'use strict';

  /**
   * The zoom from which a route's core is painted in the slope classes
   * rather than its leg colours (legs-not-slope-classes-on-the-map.md,
   * 2026-09-30). The leg lines stop here and the class lines start.
   */
  const ROUTE_SLOPE_MINZOOM = 14;

  /**
   * The numbered transitions' minzoom. At a country scale they would pile
   * onto one another and onto the start dot.
   */
  const TRANSITION_MINZOOM = 11;

  /**
   * The start dot and finish flag's minzoom: the zoom at which a route's
   * two ends are far enough apart to read as two markers.
   */
  const ENDPOINT_MINZOOM = 10;

  /** Mirrors `--color-route-line`. */
  const ROUTE_LINE_COLOUR = '#c026d3';

  /** Mirrors `--color-route-line-casing`. */
  const ROUTE_CASING_COLOUR = '#1a1916';

  /** A Planned trip's line at rest (SNOW-1731), mirroring `--color-line-planned`. */
  const PLANNED_LINE_COLOUR = '#2563eb';

  /** A Recorded trip's line at rest, mirroring `--color-line-recorded`. */
  const RECORDED_LINE_COLOUR = '#0f8a5f';

  /** A Recorded trip's lift rides at rest, mirroring `--color-line-lift`. */
  const LIFT_RIDE_COLOUR = '#78716c';

  /** The open SAC tour's halo (SNOW-1354), mirroring `--color-card`. */
  const HALO_COLOUR = '#ffffff';

  /** The zoom from which a ride's pylon rings are drawn. */
  const LIFT_PYLON_MINZOOM = 13;

  /** A lift ride's line and station ring (SNOW-994), mirroring `--color-route-lift`. */
  const LIFT_COLOUR = '#0d9488';

  /** The risk marks' two colours, mirroring `--color-slabs-elevated` / `-high`. */
  const RISK_ELEVATED_COLOUR = '#8d5aa6';
  const RISK_HIGH_COLOUR = '#47145f';

  /** A transition marker's ring, so it reads over either leg colour. */
  const TRANSITION_RING_COLOUR = '#ffffff';

  /** The map image ids the two end markers are registered under. */
  const START_ICON = 'route-start-dot';
  const END_ICON = 'route-finish-flag';

  /** The label font when a style declares none. */
  const FALLBACK_TEXT_FONT = ['Noto Sans Regular'];

  /**
   * @typedef {{type: string, features: Array<any>}} FeatureCollection
   *
   * @typedef {object} SourceIds
   * @property {string} route The route lines themselves (the flat line).
   * @property {string} legs One line per leg.
   * @property {string} slopes One line per slope-class segment.
   * @property {string} transitions One point per transition.
   * @property {string} endpoints The start and finish points.
   * @property {string} [lifts] A recorded route's lift rides and their
   *   stations (SNOW-994); its layers are added only when it is named.
   * @property {string} [risk] The stretches over elevated or high-risk
   *   ground on the day (SNOW-1723); its layer is added only when it is
   *   named.
   *
   * @typedef {object} LayerOptions
   * @property {string} prefix Every layer id starts with it.
   * @property {SourceIds} sources The sources the layers read.
   * @property {boolean} [visible] False adds the layers hidden.
   * @property {?Array<any>} [casingFilter] The flat casing's filter;
   *   defaults to `flatFilter()`.
   * @property {?Array<any>} [lineFilter] The flat line's filter; defaults
   *   to `flatFilter()`.
   * @property {Array<string>} [textFont] The transition labels' font.
   * @property {{climb: string, descent: string, line?: string}} [colours]
   *   The leg colours, and the flat line's; a route's own when omitted.
   *   An SAC tour not yet saved passes SAC's (SNOW-1310).
   * @property {boolean} [solidClimb] True draws a climb solid, without
   *   its dash: an SAC tour, because a dash on SAC's own maps means a leg
   *   needing extra care (SNOW-1307).
   * @property {boolean} [halo] True adds a slim white halo under the
   *   casings below ROUTE_SLOPE_MINZOOM: the SAC tour a reader has open,
   *   so it stands off the tours network beside it, drawn in the same
   *   blues. The line and casing stay a saved route's (SNOW-1354).
   */

  /**
   * An empty FeatureCollection — `setData` throws on a null.
   *
   * @returns {FeatureCollection}
   */
  function empty() {
    return { type: 'FeatureCollection', features: [] };
  }

  /**
   * The two leg colours, off the legs core with a literal fallback.
   *
   * The literals mirror `--color-route-rail-climb` and
   * `--color-route-rail-descent`; the fallback is only for a page where
   * the core has not loaded, where no leg is drawn and nothing reads them.
   *
   * @param {{climb: string, descent: string, line?: string}} [override] Colours that
   *   win over the route's own (LayerOptions.colours).
   * @returns {{climb: string, descent: string}}
   */
  function legColours(override) {
    if (override) return override;
    const core = self.pwaRouteLegsCore || {};
    return {
      climb: core.LEG_CLIMB_COLOUR || '#64748b',
      descent: core.LEG_DESCENT_COLOUR || '#c026d3',
    };
  }

  /**
   * The opacity of a leg's core line: `base` below ROUTE_SLOPE_MINZOOM,
   * and from there 0 for a leg of a sampled route, whose slope segments
   * take its place, and still `base` for one whose route has none.
   *
   * An opacity rather than a `maxzoom` because the switch is per route: a
   * layer's zoom range cannot vary by feature, and a `maxzoom` hid the
   * core of every route the sampler had not reached yet, leaving only its
   * casing.
   *
   * @param {number} base The opacity.
   * @returns {Array<any>} A zoom `step` expression.
   */
  function legCoreOpacity(base) {
    return [
      'step', ['zoom'], base,
      ROUTE_SLOPE_MINZOOM, ['case', ['==', ['get', 'sampled'], true], 0, base],
    ];
  }

  /**
   * The filter that keeps a legged route off the flat line and casing.
   *
   * A route the leg layers draw must leave both, or the flat line shows
   * through every seam. Null — no filter, every route flat — when the
   * legs core is not loaded: the leg layers then draw nothing, and
   * excluding the legged routes here would leave them drawn by nobody.
   *
   * A function rather than a constant because the legs core may arrive
   * after this module is parsed; the test has to run at install time.
   *
   * @returns {?Array<any>}
   */
  function flatFilter() {
    return self.pwaRouteLegsCore ? ['!', ['has', 'legs']] : null;
  }

  /**
   * The five source ids `install` adds under one prefix.
   *
   * @param {string} prefix
   * @returns {SourceIds}
   */
  function sourceIds(prefix) {
    return {
      route: prefix,
      legs: prefix + '-legs',
      slopes: prefix + '-slopes',
      transitions: prefix + '-transitions',
      endpoints: prefix + '-endpoints',
    };
  }

  /**
   * The data for each of the five sources, from one routes collection.
   *
   * The `route` entry is `withDrawableLegs`'s copy, so `flatFilter`'s
   * `has legs` test is true only of a route the leg layers actually draw.
   * Every other entry is an empty collection when its core is missing.
   *
   * @param {?FeatureCollection} collection The routes.
   * @returns {{route: FeatureCollection, legs: FeatureCollection,
   *   slopes: FeatureCollection, transitions: FeatureCollection,
   *   endpoints: FeatureCollection}}
   */
  function sourceData(collection) {
    const fc = collection || empty();
    const legs = self.pwaRouteLegsCore;
    const markers = self.pwaRouteMarkersCore;
    return {
      route: legs && legs.withDrawableLegs
        ? /** @type {FeatureCollection} */ (legs.withDrawableLegs(fc))
        : fc,
      legs: legs ? legs.legCollection(fc) : empty(),
      slopes: legs && legs.slopeSegmentCollection ? legs.slopeSegmentCollection(fc) : empty(),
      transitions: legs ? legs.transitionCollection(fc) : empty(),
      endpoints: markers ? markers.endpointsGeojson(fc) : empty(),
    };
  }

  /**
   * Merge a layout with the visibility the caller asked for.
   *
   * @param {LayerOptions} options
   * @param {Object<string, any>} layout
   * @returns {Object<string, any>}
   */
  function layoutFor(options, layout) {
    return Object.assign({ visibility: options.visible === false ? 'none' : 'visible' }, layout);
  }

  /**
   * Add a filter to a layer definition, unless it is null.
   *
   * @param {Object<string, any>} layer
   * @param {?Array<any>|undefined} filter
   * @returns {Object<string, any>}
   */
  function filtered(layer, filter) {
    if (filter) layer.filter = filter;
    return layer;
  }

  /**
   * The route's line layers, in paint order, bottom first.
   *
   * The flat casing and line (a route with no drawable legs), the legs'
   * own casing, the climb and descent cores, then the slope-class lines
   * from ROUTE_SLOPE_MINZOOM. The legs have a casing of their own,
   * narrower than the flat one's, because a leg is one of several on a
   * route and the dash on a climb needs gaps a reader can see at z12.
   *
   * TWO leg layers because a climb is DASHED and a descent solid, and
   * `line-dasharray` is not a data-driven property in MapLibre. The dash
   * carries the direction for a reader who cannot tell the two colours
   * apart. Butt caps on the dash, because round caps close the gaps.
   *
   * @param {LayerOptions} options
   * @returns {Array<Object<string, any>>}
   */
  function lineLayers(options) {
    const p = options.prefix;
    const s = options.sources;
    const flat = flatFilter();
    const colours = legColours(options.colours);
    const slopeCore = self.pwaRouteSlopeCore;
    const halo = options.halo === true;
    const legWidth = ['interpolate', ['linear'], ['zoom'], 6, 1.5, 12, 3.2, 16, 5.5];
    const legCasingWidth = ['interpolate', ['linear'], ['zoom'], 6, 3, 12, 5.5, 16, 9];
    const casingOpacity = 0.55;
    // SNOW-1354: a slim white halo under each casing, 1.25 px clear of it
    // either side, and only below ROUTE_SLOPE_MINZOOM, where the open tour
    // shares the map with the tours network in the same blues. The line
    // and casing are a saved route's own, so the two read alike; from z14
    // the slope classes set the line apart and the halo goes (Hugo,
    // 2026-11-01: the first, bolder halo was too much).
    /**
     * @param {string} id
     * @param {string} source
     * @param {?Array<any>|undefined} filter
     * @param {Array<any>} width
     * @returns {Object<string, any>}
     */
    const haloLayer = (id, source, filter, width) => filtered({
      id: id,
      type: 'line',
      source: source,
      maxzoom: ROUTE_SLOPE_MINZOOM,
      layout: layoutFor(options, { 'line-cap': 'round', 'line-join': 'round' }),
      paint: {
        'line-color': HALO_COLOUR,
        'line-opacity': 0.9,
        'line-width': width,
      },
    }, filter);
    const layers = [
      filtered({
        id: p + '-line-casing',
        type: 'line',
        source: s.route,
        layout: layoutFor(options, { 'line-cap': 'round', 'line-join': 'round' }),
        paint: {
          'line-color': ROUTE_CASING_COLOUR,
          'line-opacity': casingOpacity,
          'line-width': ['interpolate', ['linear'], ['zoom'], 6, 3, 12, 7, 16, 11],
        },
      }, options.casingFilter === undefined ? flat : options.casingFilter),
      filtered({
        id: p + '-line',
        type: 'line',
        source: s.route,
        layout: layoutFor(options, { 'line-cap': 'round', 'line-join': 'round' }),
        paint: {
          'line-color': (options.colours && options.colours.line) || ROUTE_LINE_COLOUR,
          'line-width': ['interpolate', ['linear'], ['zoom'], 6, 1.5, 12, 4, 16, 7],
        },
      }, options.lineFilter === undefined ? flat : options.lineFilter),
      {
        id: p + '-leg-casing',
        type: 'line',
        source: s.legs,
        layout: layoutFor(options, { 'line-cap': 'round', 'line-join': 'round' }),
        paint: {
          'line-color': ROUTE_CASING_COLOUR,
          'line-opacity': casingOpacity,
          'line-width': legCasingWidth,
        },
      },
      {
        id: p + '-leg-climb',
        type: 'line',
        source: s.legs,
        filter: ['==', ['get', 'climbing'], true],
        layout: layoutFor(options, {
          'line-cap': options.solidClimb ? 'round' : 'butt',
          'line-join': 'round',
        }),
        paint: Object.assign(
          {
            'line-color': colours.climb,
            'line-opacity': legCoreOpacity(1),
            'line-width': legWidth,
          },
          // In line-widths, so the dash keeps its proportions as the line
          // thickens with zoom.
          options.solidClimb ? {} : { 'line-dasharray': [2, 1.5] },
        ),
      },
      {
        id: p + '-leg-descent',
        type: 'line',
        source: s.legs,
        filter: ['!=', ['get', 'climbing'], true],
        layout: layoutFor(options, { 'line-cap': 'round', 'line-join': 'round' }),
        paint: {
          'line-color': colours.descent,
          'line-opacity': legCoreOpacity(1),
          'line-width': legWidth,
        },
      },
    ];
    if (halo) {
      // Under the flat casing (index 0) and the leg casing (index 2).
      const flatCasingFilter = options.casingFilter === undefined ? flat : options.casingFilter;
      layers.splice(2, 0, haloLayer(
        p + '-leg-halo', s.legs, null,
        ['interpolate', ['linear'], ['zoom'], 6, 5.5, 12, 8, 16, 11.5],
      ));
      layers.unshift(haloLayer(
        p + '-line-halo', s.route, flatCasingFilter,
        ['interpolate', ['linear'], ['zoom'], 6, 5.5, 12, 9.5, 16, 13.5],
      ));
    }
    // A segment the terrain had no answer for is its own layer in the
    // unknown grey: `step` needs a number, and falling on the ramp's first
    // stop would paint unsurveyed ground as gentle.
    for (const unknown of [false, true]) {
      layers.push({
        id: p + (unknown ? '-slope-unknown' : '-slope-line'),
        type: 'line',
        source: s.slopes,
        minzoom: ROUTE_SLOPE_MINZOOM,
        filter: unknown ? ['==', ['get', 'unknown'], true] : ['!=', ['get', 'unknown'], true],
        layout: layoutFor(options, { 'line-cap': 'butt', 'line-join': 'round' }),
        paint: {
          'line-color': unknown
            ? ((slopeCore && slopeCore.UNKNOWN_COLOUR) || ROUTE_LINE_COLOUR)
            : (slopeCore ? slopeCore.colourExpression() : ROUTE_LINE_COLOUR),
          'line-opacity': 1,
          'line-width': ['interpolate', ['linear'], ['zoom'], 12, 3.2, 16, 5.5],
        },
      });
    }
    if (s.lifts) layers.push(...liftLayers(options));
    if (s.risk) layers.unshift(riskLayer(options));
    return layers;
  }

  /**
   * The risk marks (SNOW-1723): a band behind the line wherever it crosses
   * ground the SLABS model rates elevated or high that day, in the colour the
   * map paints that ground. High is wider as well, so the two do not rest on
   * hue alone. Under every casing: the line keeps its legs and its slope
   * classes, and the band shows either side of it. Added only for a caller
   * that names a `risk` source, which is the map page's saved routes; the
   * features are route_risk_core.js's `riskCollection`.
   *
   * @param {LayerOptions} options
   * @returns {Object<string, any>}
   */
  function riskLayer(options) {
    /** @param {number} elevated @param {number} high */
    const width = (elevated, high) => ['case', ['==', ['get', 'risk'], 'high'], high, elevated];
    return {
      id: options.prefix + '-risk',
      type: 'line',
      source: /** @type {string} */ (options.sources.risk),
      // Butt caps: a round one would run on over ground of another class.
      layout: layoutFor(options, { 'line-cap': 'butt', 'line-join': 'round' }),
      paint: {
        'line-color': ['case', ['==', ['get', 'risk'], 'high'], RISK_HIGH_COLOUR, RISK_ELEVATED_COLOUR],
        'line-width': [
          'interpolate', ['linear'], ['zoom'],
          6, width(5, 6.5), 12, width(10, 14), 16, width(16, 22),
        ],
      },
    };
  }

  /**
   * A recorded route's lift rides (SNOW-994): a thin teal line where the
   * route's own line stops (route_legs_core.js leaves a ride out of the
   * legs and the slope classes), a small ring per pylon from z13 and a
   * ring at each station: the base map's lift symbol, in the lift teal. Added only for a caller that names a `lifts` source — the
   * map page's saved routes, and a recorded trip's line on the map
   * (`install`'s `lifts`), which may carry `lift_ranges`.
   * The source is route_lifts_core.js's `liftCollection`, which tags its
   * lines and stations by `role`. No symbol layer: the kind is the point
   * card's to say.
   *
   * @param {LayerOptions} options
   * @returns {Array<Object<string, any>>}
   */
  function liftLayers(options) {
    const p = options.prefix;
    const source = /** @type {string} */ (options.sources.lifts);
    const lifts = self.pwaRouteLiftsCore;
    const colour = (lifts && lifts.LIFT_COLOUR) || LIFT_COLOUR;
    return [
      {
        id: p + '-lift',
        type: 'line',
        source: source,
        filter: ['==', ['get', 'role'], 'line'],
        layout: layoutFor(options, { 'line-cap': 'round', 'line-join': 'round' }),
        paint: {
          'line-color': colour,
          'line-width': ['interpolate', ['linear'], ['zoom'], 6, 1, 12, 2, 16, 3],
        },
      },
      {
        // A ring per pylon, the base map's own lift symbol in the lift
        // teal. From z13: further out 150 m is a few pixels and the rings
        // would run together into a bead chain.
        id: p + '-lift-pylons',
        type: 'circle',
        source: source,
        minzoom: LIFT_PYLON_MINZOOM,
        filter: ['==', ['get', 'role'], 'pylon'],
        layout: layoutFor(options, {}),
        paint: {
          'circle-color': TRANSITION_RING_COLOUR,
          'circle-radius': ['interpolate', ['linear'], ['zoom'], 13, 2.5, 16, 4],
          'circle-stroke-color': colour,
          'circle-stroke-width': ['interpolate', ['linear'], ['zoom'], 13, 1.5, 16, 2],
        },
      },
      {
        id: p + '-lift-stations',
        type: 'circle',
        source: source,
        filter: ['==', ['get', 'role'], 'station'],
        layout: layoutFor(options, {}),
        paint: {
          'circle-color': TRANSITION_RING_COLOUR,
          'circle-radius': ['interpolate', ['linear'], ['zoom'], 6, 2, 12, 3.5, 16, 5],
          'circle-stroke-color': colour,
          'circle-stroke-width': 2,
        },
      },
    ];
  }

  /**
   * A trip's line at rest, by kind (SNOW-1731), in paint order, bottom
   * first: a casing under each kind, the Planned line dashed blue, the
   * Recorded line solid green, then a Recorded day's lift rides, thin and
   * dashed. Only the map page draws these, from `/trips/lines.geojson`
   * (map_lines_core.js); the trip page and the meeting picker draw one
   * trip's own line with `lineLayers`.
   *
   * SNOW-1742: Planned and Recorded have a casing each (`-planned-casing`,
   * `-recorded-casing`), both under both lines, because two switches draw
   * them: Routes the planned pair, Your recordings the recorded line, its
   * casing and its lift rides. `plannedVisible` and `recordedVisible` say
   * whether each starts drawn; either left out takes `visible`.
   *
   * The widths are the flat route line's, so the three kinds read as one
   * family; the dash on Planned, like the climb's, is in line-widths.
   *
   * @param {{prefix: string, source: string, visible?: boolean,
   *   plannedVisible?: boolean, recordedVisible?: boolean}} options
   * @returns {Array<Object<string, any>>}
   */
  function kindLineLayers(options) {
    const p = options.prefix;
    const source = options.source;
    const sources = sourceIds(p);
    /**
     * @param {boolean|undefined} own
     * @returns {LayerOptions}
     */
    const visibility = (own) => ({
      prefix: p, sources: sources, visible: own === undefined ? options.visible : own,
    });
    const planned = visibility(options.plannedVisible);
    const recorded = visibility(options.recordedVisible);
    const width = ['interpolate', ['linear'], ['zoom'], 6, 1.5, 12, 4, 16, 7];
    const line = ['==', ['get', 'role'], 'line'];
    const ofKind = (/** @type {string} */ kind) => ['all', line, ['==', ['get', 'kind'], kind]];
    /**
     * @param {string} kind
     * @param {LayerOptions} shown
     * @returns {Object<string, any>}
     */
    const casing = (kind, shown) => ({
      id: p + '-' + kind + '-casing',
      type: 'line',
      source: source,
      filter: ofKind(kind),
      layout: layoutFor(shown, { 'line-cap': 'round', 'line-join': 'round' }),
      paint: {
        'line-color': ROUTE_CASING_COLOUR,
        'line-opacity': 0.55,
        'line-width': ['interpolate', ['linear'], ['zoom'], 6, 3, 12, 7, 16, 11],
      },
    });
    return [
      casing('planned', planned),
      casing('recorded', recorded),
      {
        id: p + '-planned',
        type: 'line',
        source: source,
        filter: ofKind('planned'),
        layout: layoutFor(planned, { 'line-cap': 'butt', 'line-join': 'round' }),
        paint: {
          'line-color': PLANNED_LINE_COLOUR,
          'line-width': width,
          'line-dasharray': [2, 1.5],
        },
      },
      {
        id: p + '-recorded',
        type: 'line',
        source: source,
        filter: ofKind('recorded'),
        layout: layoutFor(recorded, { 'line-cap': 'round', 'line-join': 'round' }),
        paint: {
          'line-color': RECORDED_LINE_COLOUR,
          'line-width': width,
        },
      },
      {
        id: p + '-lift',
        type: 'line',
        source: source,
        filter: ['==', ['get', 'role'], 'lift'],
        layout: layoutFor(recorded, { 'line-cap': 'butt', 'line-join': 'round' }),
        paint: {
          'line-color': LIFT_RIDE_COLOUR,
          'line-width': ['interpolate', ['linear'], ['zoom'], 6, 1, 12, 1.5, 16, 2.5],
          'line-dasharray': [2, 2],
        },
      },
    ];
  }

  /**
   * The route's marker layers, in paint order, bottom first.
   *
   * A circle at each transition in the colour of the leg it OPENS, its
   * number as a symbol over it, then the start dot and finish flag. The
   * circle carries the position on its own; the number needs glyphs, and
   * a style that fails to load them leaves it out without taking the
   * marker with it. Every marker allows overlap: a dropped transition
   * would renumber the route in the reader's head, and a dropped end
   * would leave a short track with one end.
   *
   * @param {LayerOptions} options
   * @returns {Array<Object<string, any>>}
   */
  function markLayers(options) {
    const p = options.prefix;
    const s = options.sources;
    const colours = legColours(options.colours);
    return [
      {
        id: p + '-transitions',
        type: 'circle',
        source: s.transitions,
        minzoom: TRANSITION_MINZOOM,
        layout: layoutFor(options, {}),
        paint: {
          'circle-color': ['case', ['get', 'climbing'], colours.climb, colours.descent],
          'circle-radius': 7,
          'circle-stroke-color': TRANSITION_RING_COLOUR,
          'circle-stroke-width': 1.5,
        },
      },
      {
        id: p + '-transition-labels',
        type: 'symbol',
        source: s.transitions,
        minzoom: TRANSITION_MINZOOM,
        layout: layoutFor(options, {
          'text-field': ['to-string', ['get', 'n']],
          'text-font': options.textFont || FALLBACK_TEXT_FONT,
          'text-size': 10,
          'text-allow-overlap': true,
          'text-ignore-placement': true,
        }),
        paint: {
          'text-color': TRANSITION_RING_COLOUR,
        },
      },
      {
        id: p + '-endpoints',
        type: 'symbol',
        source: s.endpoints,
        minzoom: ENDPOINT_MINZOOM,
        layout: layoutFor(options, {
          'icon-image': ['case', ['==', ['get', 'role'], 'start'], START_ICON, END_ICON],
          'icon-allow-overlap': true,
          'icon-ignore-placement': true,
          // The dot is centred on its point; the flag hangs off a pole
          // whose foot is the point.
          'icon-anchor': ['case', ['==', ['get', 'role'], 'start'], 'center', 'bottom-left'],
        }),
      },
    ];
  }

  /**
   * A `#rrggbb` colour as its three channels.
   *
   * @param {string} hex
   * @returns {[number, number, number]}
   */
  function channels(hex) {
    const value = parseInt(hex.slice(1), 16);
    return [(value >> 16) & 0xff, (value >> 8) & 0xff, value & 0xff];
  }

  /**
   * Register the start dot and finish flag, unless the style holds them.
   *
   * `setStyle` drops every registered image with every layer, so this is
   * called on each install, and `hasImage` makes the repeat call free. The
   * core's own PIXEL_RATIO goes with each image: the icon is sized in
   * device pixels.
   *
   * @param {any} map A MapLibre map.
   * @returns {void}
   */
  function ensureMarkerImages(map) {
    const core = self.pwaRouteMarkersCore;
    if (!core) return;
    const ratio = { pixelRatio: core.PIXEL_RATIO };
    if (!map.hasImage(START_ICON)) {
      map.addImage(START_ICON, core.startDotPixels(...channels(ROUTE_LINE_COLOUR)), ratio);
    }
    if (!map.hasImage(END_ICON)) {
      map.addImage(END_ICON, core.finishFlagPixels(...channels(ROUTE_CASING_COLOUR)), ratio);
    }
  }

  /**
   * Whether a `text-font` value is a literal stack rather than an
   * expression.
   *
   * Both are arrays of strings — `['get', 'font']` is one too — so an
   * array headed by an operator name (lowercase, no spaces, as every
   * MapLibre operator is and no font name is) is refused.
   *
   * @param {*} font
   * @returns {boolean}
   */
  function isFontStack(font) {
    return Array.isArray(font)
      && font.length > 0
      && font.every((v) => typeof v === 'string')
      && !/^[a-z-]+$/.test(font[0]);
  }

  /**
   * A literal font stack the style's own symbol layers use.
   *
   * The transition numbers are a symbol, and a symbol's font has to be
   * one the basemap's glyph server serves. The first literal stack a
   * symbol layer names is enough for a page with one route on it; `map.js`
   * picks the most-used one, for the reasons it gives.
   *
   * @param {?{layers?: Array<any>}} style A MapLibre style.
   * @returns {Array<string>}
   */
  function styleTextFont(style) {
    const layers = (style && style.layers) || [];
    for (const layer of layers) {
      const font = layer && layer.type === 'symbol' && layer.layout && layer.layout['text-font'];
      if (isFontStack(font)) return font;
    }
    return FALLBACK_TEXT_FONT;
  }

  /**
   * Add a route's five sources and every layer, for a page that has
   * nothing to interleave with them.
   *
   * Idempotent, guarded on the route source, so a style reload cannot
   * duplicate layers.
   *
   * @param {any} map A MapLibre map.
   * @param {?FeatureCollection} collection The routes to draw.
   * @param {{prefix: string, textFont?: Array<string>, colours?: {climb: string, descent: string, line?: string}, solidClimb?: boolean, halo?: boolean, lifts?: boolean}} options
   *   `textFont` is the transition labels' font; the style's own when
   *   omitted. `colours` and `solidClimb` as LayerOptions. `lifts` adds a
   *   `<prefix>-lifts` source of the routes' lift rides and draws them, as
   *   the map's saved routes are: the slope classes leave a ride out, so
   *   a recorded day without it would lose its lifts from z14.
   * @returns {SourceIds}
   */
  function install(map, collection, options) {
    const sources = sourceIds(options.prefix);
    if (map.getSource(sources.route)) return sources;
    ensureMarkerImages(map);
    const data = sourceData(collection);
    // The five sources `sourceIds` names; `risk` is optional and added by
    // map.js's own install, never here (SNOW-1723).
    for (const key of /** @type {Array<Exclude<keyof SourceIds, 'lifts'|'risk'>>} */ (Object.keys(sources))) {
      map.addSource(sources[key], { type: 'geojson', data: data[key] });
    }
    const liftsCore = self.pwaRouteLiftsCore;
    if (options.lifts && liftsCore && liftsCore.liftCollection) {
      sources.lifts = options.prefix + '-lifts';
      map.addSource(sources.lifts, {
        type: 'geojson',
        data: liftsCore.liftCollection(collection || empty()),
      });
    }
    const layerOptions = {
      prefix: options.prefix,
      sources: sources,
      textFont: options.textFont || styleTextFont(map.getStyle ? map.getStyle() : null),
      colours: options.colours,
      solidClimb: options.solidClimb,
      halo: options.halo,
    };
    for (const layer of lineLayers(layerOptions).concat(markLayers(layerOptions))) {
      map.addLayer(layer);
    }
    return sources;
  }

  /**
   * How strongly a route that is not the selected one shows: the GPX
   * Explorer's fade (explorer_core.js FADE_OPACITY), so the two read alike.
   */
  const SELECTION_FADE = 0.3;

  /** The opacity paint properties a dimmed layer scales, by layer type. */
  const SELECTION_PAINT = Object.freeze({
    fill: ['fill-opacity'],
    line: ['line-opacity'],
    circle: ['circle-opacity', 'circle-stroke-opacity'],
    symbol: ['icon-opacity', 'text-opacity'],
  });

  /**
   * Whether an expression reads the zoom as its input: a zoom `step` or
   * `interpolate` must stay the outermost expression, so the selection's
   * `case` goes inside each of its outputs instead of round it.
   *
   * @param {any} value
   * @returns {boolean}
   */
  function isZoomCurve(value) {
    if (!Array.isArray(value)) return false;
    const input = value[0] === 'step' ? value[1] : value[0] === 'interpolate' ? value[2] : null;
    return Array.isArray(input) && input.length === 1 && input[0] === 'zoom';
  }

  /**
   * One opacity, kept on the selected route's features and scaled by
   * SELECTION_FADE on every other's.
   *
   * @param {any} value The layer's own opacity; unset is MapLibre's 1.
   * @param {Array<any>|boolean} match True of the selected route's features.
   * @param {any} [lit] What the selected feature shows instead of its own
   *   opacity, when the layer names one. Not combined with a zoom curve.
   * @returns {any}
   */
  function selectedOpacity(value, match, lit) {
    const base = value === undefined || value === null ? 1 : value;
    if (isZoomCurve(base)) {
      const out = base.slice();
      // A step's outputs sit at 2, 4, …; an interpolate's at 4, 6, ….
      const first = base[0] === 'step' ? 2 : 4;
      for (let i = first; i < out.length; i += 2) out[i] = selectedOpacity(out[i], match);
      return out;
    }
    const faded = typeof base === 'number' ? base * SELECTION_FADE : ['*', SELECTION_FADE, base];
    if (match === false) return faded;
    return ['case', match, lit === undefined ? base : lit, faded];
  }

  /**
   * The opacities that light the selected route and dim every other one.
   *
   * `selection` is what is open in the route panel:
   *
   *   - null: nothing. Every layer gets its own opacity back.
   *   - `{uuid}` or `{token}`: a route in these layers, by the identity its
   *     drawn features carry (route_legs_core.js `routeIdentity`; a pending
   *     share has only the token). That route keeps its opacity and every
   *     other is scaled by SELECTION_FADE.
   *   - `{key, value}`: a feature whose `key` property is `value`: a pin by
   *     its slug, uuid or short id, a weather symbol by its short id
   *     (map.js `paintPointSelection`, 2026-12-04).
   *   - `{}`: a route drawn elsewhere, a trip's or a tour's. Every route
   *     here is dimmed.
   *
   * @param {Array<{id: string, type: string, paint?: Object<string, any>, lit?: Object<string, any>}>} layers
   *   The layer definitions as `lineLayers` and `markLayers` answered them,
   *   so the opacity put back is the drawing's own. A layer's `lit`, when
   *   set, is what the selected feature shows instead of its own opacity:
   *   a wildlife rest zone out of season is lit as one in force.
   * @param {?{uuid?: ?string, token?: ?string, key?: string, value?: any}} selection
   * @returns {Array<[string, string, any]>} `[layer id, property, value]`
   *   for `map.setPaintProperty`; an unset value puts MapLibre's default back.
   */
  function selectionPaint(layers, selection) {
    /** @type {Array<any>|boolean} */
    let match = false;
    if (selection && selection.uuid) match = ['==', ['get', 'uuid'], String(selection.uuid)];
    else if (selection && selection.token) match = ['==', ['get', 'token'], String(selection.token)];
    else if (selection && selection.key) {
      match = ['==', ['get', selection.key], String(selection.value)];
    }
    /** @type {Array<[string, string, any]>} */
    const out = [];
    for (const layer of layers || []) {
      const properties = SELECTION_PAINT[/** @type {'fill'|'line'|'circle'|'symbol'} */ (layer.type)] || [];
      for (const property of properties) {
        const own = layer.paint ? layer.paint[property] : undefined;
        const lit = layer.lit ? layer.lit[property] : undefined;
        out.push([layer.id, property, selection ? selectedOpacity(own, match, lit) : own]);
      }
    }
    return out;
  }

  self.pwaRouteDrawingCore = Object.freeze({
    ROUTE_SLOPE_MINZOOM: ROUTE_SLOPE_MINZOOM,
    TRANSITION_MINZOOM: TRANSITION_MINZOOM,
    ENDPOINT_MINZOOM: ENDPOINT_MINZOOM,
    ROUTE_LINE_COLOUR: ROUTE_LINE_COLOUR,
    ROUTE_CASING_COLOUR: ROUTE_CASING_COLOUR,
    START_ICON: START_ICON,
    END_ICON: END_ICON,
    legCoreOpacity: legCoreOpacity,
    flatFilter: flatFilter,
    sourceIds: sourceIds,
    sourceData: sourceData,
    lineLayers: lineLayers,
    markLayers: markLayers,
    ensureMarkerImages: ensureMarkerImages,
    styleTextFont: styleTextFont,
    install: install,
    PLANNED_LINE_COLOUR: PLANNED_LINE_COLOUR,
    RECORDED_LINE_COLOUR: RECORDED_LINE_COLOUR,
    LIFT_RIDE_COLOUR: LIFT_RIDE_COLOUR,
    kindLineLayers: kindLineLayers,
    SELECTION_FADE: SELECTION_FADE,
    SELECTION_PAINT: SELECTION_PAINT,
    selectionPaint: selectionPaint,
  });
})();
