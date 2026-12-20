// @ts-check
/*
 * static/js/storm_wind.js — the weather page's wind as moving particles
 * (SNOW-1695).
 *
 * Under the map, where the timeline is offered, templates/weather_site/
 * _weather_map.html renders a Wind switch, off by default, and a plain 2D
 * <canvas> over the MapLibre canvas, under the wind-arrow SVG, with
 * pointer-events none, so it never blocks a pan, a zoom or a tap. No
 * MapLibre layer and no dependency.
 *
 * ## The data
 *
 * The first time the switch is turned on, `data-wind-url`
 * (apps/weather_site/views.weather_wind) is fetched once: the timeline's
 * axis of hours, each grid point's `[lon, lat]` and its 700 hPa (3,000 m)
 * wind at every hour as integer u/v in km/h, null where it has none. A
 * 404 or a failed fetch turns the switch off, disables it and says
 * "unavailable"; it is never polled.
 *
 * Once per load, `buildWeights` lays a STEP-degree lattice over the page's
 * bounds (#storm-map-layers `bounds`, padded by PAD) and gives each node
 * the nearest four grid points with inverse-distance weights. Each hour
 * `fillField` fills the lattice from those weights, skipping a neighbour
 * with no wind that hour and renormalising the rest; a node with none is
 * empty, and no particle moves there. `sampleField` reads the lattice
 * bilinearly, over its valid nodes.
 *
 * ## Which hour
 *
 * The controller always tracks the selected hour, while the switch is off
 * and while the fetch is pending, and draws the latest one once the data
 * is in. Before the timeline is used, it is 12:00 UTC of the shown day
 * (the map root's `data-shown-day`, then each `storm-days:shown`). Once
 * the timeline dispatches its first `storm-timeline:hour` (storm_timeline.js
 * HOUR_EVENT, hourly mode only), each one names the hour and the noon
 * rule stops, until a day is picked: a day marker, a drag of the
 * timeline (which snaps to days) or Back sends `storm-days:shown`, the
 * timeline goes back to the whole day, and so does the wind, to that
 * day's noon (Hugo, 20 Dec 2026). An hour with no wind
 * anywhere draws nothing, with the switch left on; the next hour with wind
 * draws again.
 *
 * A past day (SNOW-1698, in #storm-map-layers `past`) has no hours: its
 * `storm-days:shown` ends hourly mode and selects its noon, which the
 * payload lacks, so the canvas clears and nothing is drawn over it. Back
 * on a forecast day the noon rule holds until the timeline's next hour.
 *
 * ## Drawing
 *
 * Particles live in lon/lat and are projected with `map.project` each
 * frame, so they stay over the right places. Each moves with the wind at
 * PX_PER_KMH screen pixels a frame per km/h, so it looks the same at every
 * zoom, and is drawn more opaque the stronger the wind (`alphaFor`):
 * faster and brighter where it is stronger. Trails fade by dimming the
 * canvas a little each frame. The count is capped by the canvas's area
 * (one per AREA_PER_PARTICLE px², at most MAX_PARTICLES) and the pixel
 * ratio at 1. A particle that ages out, leaves the view or reaches an
 * empty node is respawned somewhere in view with wind.
 *
 * `movestart` clears the canvas and pauses; `moveend` resizes, reseeds
 * and resumes, so a pan or zoom leaves no smear. A hidden tab and the
 * switch turned off stop the loop; off also clears the canvas.
 *
 * ## Reduced motion
 *
 * With `prefers-reduced-motion: reduce` (and when it changes) nothing
 * moves: still streaks, each traced along the hour's wind from a lattice
 * of seeds over the view, are drawn once per hour, and again on `moveend`
 * and on a resize.
 *
 * NO USER-FACING LITERALS: every word comes from the root's data-string-*
 * attributes (on, off, unavailable), rendered by the template.
 *
 * Markup contract:
 *   [data-storm-wind]           the switch's row; data-wind-url and the
 *                               data-string-* labels.
 *   #storm-wind-switch          the switch (includes/_switch.html).
 *   [data-storm-wind-note]      the visible note: the on string, or
 *                               unavailable.
 *   [data-storm-wind-status]    the polite live region.
 *   [data-storm-wind-canvas]    the canvas over the map.
 *   [data-storm-wind-arrows]    the edge arrows (the day's mean wind); hidden
 *                               while the switch is on, since the streaks
 *                               show the wind where it is (Hugo, 20 Dec 2026).
 *   [data-storm-wind-strength]  the Wind slider: the canvas's opacity, as a
 *                               percentage, kept in localStorage under
 *                               STRENGTH_KEY; disabled while the switch is off.
 *   [data-storm-map]            the map root; its data-shown-day.
 *   #storm-map-layers           its `bounds` and `past` days.
 *
 * ## Exports (frozen `self.pwaStormWind`)
 *
 *   STRENGTH_KEY, STEP, PAD, MAX_PARTICLES, AREA_PER_PARTICLE, PX_PER_KMH, MAX_AGE, SHOWN_EVENT, HOUR_EVENT
 *   buildWeights(points, box, step) → the lattice and each node's neighbours and weights
 *   fillField(weights, u, v, hour)  → the hour's field: u, v, valid, any
 *   sampleField(field, lon, lat)    → {u, v, speed} at a place, or null
 *   stepParticle(particle, field, degPerKmh, box, maxAge) → whether it lives on
 *   alphaFor(speed)                 → a trail's opacity for a wind speed
 *   noonOf(day)                     → that day's 12:00 UTC, ISO-8601
 *   init(doc)                       → the switch's controller, or null
 */

(function () {
  'use strict';

  /** Where the Wind slider's setting is kept, as a percentage. */
  var STRENGTH_KEY = 'snowdesk:storm-wind-strength';

  /** The lattice's spacing, in degrees. */
  var STEP = 0.25;

  /** How far past the page's bounds the lattice reaches, in degrees. */
  var PAD = 0.5;

  /** How many grid points each lattice node is weighted from. */
  var NEIGHBOURS = 4;

  /** The most particles drawn, however large the canvas. */
  var MAX_PARTICLES = 1500;

  /** One particle per this many px² of canvas. */
  var AREA_PER_PARTICLE = 450;

  /** How far a particle moves each frame, in px per km/h of wind. */
  var PX_PER_KMH = 0.04;

  /** The most frames a particle lives before it is respawned. */
  var MAX_AGE = 90;

  /** How much of the trails each frame keeps. */
  var TRAIL_KEEP = 0.92;

  /** The wind speed, in km/h, at which a trail is fully opaque. */
  var BRIGHT_KMH = 80;

  /** The faintest trail, in the lightest wind. */
  var MIN_ALPHA = 0.2;

  /** How many opacity steps the trails are batched into. */
  var ALPHA_STEPS = 5;

  /** The still streaks: seed spacing (px), steps and px per step per km/h. */
  var STILL = Object.freeze({ spacing: 36, steps: 12, pxPerKmh: 0.12 });

  /** The event storm_days.js dispatches after a reader shows a day. */
  var SHOWN_EVENT = 'storm-days:shown';

  /** The event storm_timeline.js dispatches for each hour drawn in hourly mode. */
  var HOUR_EVENT = 'storm-timeline:hour';

  /** The media query that stops the particles. */
  var REDUCED_MOTION = '(prefers-reduced-motion: reduce)';

  /**
   * @typedef {{west: number, south: number, east: number, north: number}} Box
   * @typedef {{west: number, south: number, step: number, cols: number, rows: number,
   *     index: Int32Array, weight: Float64Array}} Weights
   * @typedef {{weights: Weights, u: Float64Array, v: Float64Array, valid: Uint8Array,
   *     any: boolean}} Field
   * @typedef {{lon: number, lat: number, prevLon: number, prevLat: number, age: number,
   *     speed: number}} Particle
   * @typedef {{run: string, times: string[], points: number[][],
   *     u: Array<Array<?number>>, v: Array<Array<?number>>}} Wind
   */

  /**
   * The lattice over a box, and each node's nearest grid points, by
   * inverse squared distance (longitude scaled by the box's mid-latitude).
   *
   * @param {number[][]} points Each grid point's `[lon, lat]`.
   * @param {Box} box The area to cover.
   * @param {number} step The lattice's spacing, in degrees.
   * @returns {Weights} `index` and `weight`, NEIGHBOURS per node, row by
   *     row from the south-west; an unused slot's index is -1.
   */
  function buildWeights(points, box, step) {
    var cols = Math.max(1, Math.floor((box.east - box.west) / step) + 1);
    var rows = Math.max(1, Math.floor((box.north - box.south) / step) + 1);
    var nodes = cols * rows;
    var index = new Int32Array(nodes * NEIGHBOURS).fill(-1);
    var weight = new Float64Array(nodes * NEIGHBOURS);
    var scale = Math.cos((((box.south + box.north) / 2) * Math.PI) / 180);
    for (var row = 0; row < rows; row++) {
      var lat = box.south + row * step;
      for (var col = 0; col < cols; col++) {
        var lon = box.west + col * step;
        /** @type {Array<{at: number, d: number}>} */
        var nearest = [];
        for (var at = 0; at < points.length; at++) {
          var dx = (points[at][0] - lon) * scale;
          var dy = points[at][1] - lat;
          var d = dx * dx + dy * dy;
          if (nearest.length < NEIGHBOURS || d < nearest[nearest.length - 1].d) {
            nearest.push({ at: at, d: d });
            nearest.sort(function (a, b) {
              return a.d - b.d;
            });
            if (nearest.length > NEIGHBOURS) nearest.pop();
          }
        }
        var base = (row * cols + col) * NEIGHBOURS;
        for (var n = 0; n < nearest.length; n++) {
          index[base + n] = nearest[n].at;
          // A node on a grid point takes it alone: a huge weight, not 1/0.
          weight[base + n] = 1 / Math.max(nearest[n].d, 1e-12);
        }
      }
    }
    return { west: box.west, south: box.south, step: step, cols: cols, rows: rows, index: index, weight: weight };
  }

  /**
   * One hour's field on the lattice, from the cached weights.
   *
   * @param {Weights} weights From buildWeights.
   * @param {Array<Array<?number>>} u Each point's east component per hour.
   * @param {Array<Array<?number>>} v Each point's north component per hour.
   * @param {number} hour The hour's index on the axis.
   * @returns {Field} Per node its u and v (km/h) and whether it has wind;
   *     `any`, whether any node has.
   */
  function fillField(weights, u, v, hour) {
    var nodes = weights.cols * weights.rows;
    var fu = new Float64Array(nodes);
    var fv = new Float64Array(nodes);
    var valid = new Uint8Array(nodes);
    var any = false;
    for (var node = 0; node < nodes; node++) {
      var total = 0;
      var su = 0;
      var sv = 0;
      for (var n = 0; n < NEIGHBOURS; n++) {
        var at = weights.index[node * NEIGHBOURS + n];
        if (at < 0) continue;
        var east = u[at] ? u[at][hour] : null;
        var north = v[at] ? v[at][hour] : null;
        if (typeof east !== 'number' || typeof north !== 'number') continue;
        var w = weights.weight[node * NEIGHBOURS + n];
        total += w;
        su += w * east;
        sv += w * north;
      }
      if (total > 0) {
        fu[node] = su / total;
        fv[node] = sv / total;
        valid[node] = 1;
        any = true;
      }
    }
    return { weights: weights, u: fu, v: fv, valid: valid, any: any };
  }

  /**
   * The wind at a place, bilinear over the lattice's valid nodes round it.
   *
   * @param {Field} field From fillField.
   * @param {number} lon
   * @param {number} lat
   * @returns {?{u: number, v: number, speed: number}} km/h; null off the
   *     lattice or where no node round it has wind.
   */
  function sampleField(field, lon, lat) {
    var grid = field.weights;
    var x = (lon - grid.west) / grid.step;
    var y = (lat - grid.south) / grid.step;
    if (!(x >= 0 && y >= 0 && x <= grid.cols - 1 && y <= grid.rows - 1)) return null;
    var col = Math.min(Math.floor(x), Math.max(0, grid.cols - 2));
    var row = Math.min(Math.floor(y), Math.max(0, grid.rows - 2));
    var fx = x - col;
    var fy = y - row;
    var total = 0;
    var su = 0;
    var sv = 0;
    for (var dy = 0; dy < 2; dy++) {
      for (var dx = 0; dx < 2; dx++) {
        var c = col + dx;
        var r = row + dy;
        if (c >= grid.cols || r >= grid.rows) continue;
        var node = r * grid.cols + c;
        if (!field.valid[node]) continue;
        var w = (dx ? fx : 1 - fx) * (dy ? fy : 1 - fy);
        total += w;
        su += w * field.u[node];
        sv += w * field.v[node];
      }
    }
    if (!(total > 0)) return null;
    var east = su / total;
    var north = sv / total;
    return { u: east, v: north, speed: Math.sqrt(east * east + north * north) };
  }

  /**
   * Move a particle one frame with the wind where it is.
   *
   * @param {Particle} particle Moved in place; its previous place kept.
   * @param {Field} field From fillField.
   * @param {number} degPerKmh Degrees of longitude a frame per km/h.
   * @param {Box} box Where particles may be: the view.
   * @param {number} maxAge Frames before it is respawned.
   * @returns {boolean} False when it must be respawned: no wind where it
   *     is or lands, out of the box, or aged out.
   */
  function stepParticle(particle, field, degPerKmh, box, maxAge) {
    var here = sampleField(field, particle.lon, particle.lat);
    if (!here || particle.age >= maxAge) return false;
    particle.prevLon = particle.lon;
    particle.prevLat = particle.lat;
    // Mercator: a degree of latitude is 1/cos(lat) times a degree of
    // longitude on screen, so the same km/h moves the same pixels.
    particle.lon += here.u * degPerKmh;
    particle.lat += here.v * degPerKmh * Math.cos((particle.lat * Math.PI) / 180);
    particle.age += 1;
    particle.speed = here.speed;
    if (
      particle.lon < box.west ||
      particle.lon > box.east ||
      particle.lat < box.south ||
      particle.lat > box.north
    ) {
      return false;
    }
    return sampleField(field, particle.lon, particle.lat) !== null;
  }

  /**
   * A trail's opacity: brighter the stronger the wind.
   *
   * @param {number} speed km/h.
   * @returns {number} From MIN_ALPHA to 1, at BRIGHT_KMH and above.
   */
  function alphaFor(speed) {
    return MIN_ALPHA + (1 - MIN_ALPHA) * Math.min(1, Math.max(0, speed) / BRIGHT_KMH);
  }

  /**
   * @param {string} day YYYY-MM-DD.
   * @returns {string} That day's 12:00 UTC, as the payload writes hours.
   */
  function noonOf(day) {
    return day + 'T12:00:00+00:00';
  }

  /**
   * Read a json_script payload.
   *
   * @param {Document} doc
   * @param {string} id
   * @returns {any} The parsed value, or null.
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
   * Wire the Wind switch on the page.
   *
   * @param {Document} doc
   * @returns {?{setOn: function(boolean): Promise<void>,
   *     state: function(): {on: boolean, failed: boolean, hour: string, hourly: boolean,
   *     looping: boolean, moving: boolean, drawn: number, particles: number, any: boolean}}}
   *     The controller, or null when the page has no switch.
   */
  function init(doc) {
    var found = /** @type {?HTMLElement} */ (doc.querySelector('[data-storm-wind]'));
    var input = /** @type {?HTMLInputElement} */ (doc.getElementById('storm-wind-switch'));
    var surface = /** @type {?HTMLCanvasElement} */ (doc.querySelector('[data-storm-wind-canvas]'));
    if (!found || !input || !surface) return null;
    var root = /** @type {HTMLElement} */ (found);
    var toggle = /** @type {HTMLInputElement} */ (input);
    var canvas = /** @type {HTMLCanvasElement} */ (surface);
    var note = root.querySelector('[data-storm-wind-note]');
    var arrows = doc.querySelector('[data-storm-wind-arrows]');
    var status = root.querySelector('[data-storm-wind-status]');
    var mapRoot = doc.querySelector('[data-storm-map]');
    var layers = readJson(doc, 'storm-map-layers');
    var bounds = layers && layers.bounds;
    /** @type {string[]} */
    var past = (layers && Array.isArray(layers.past) && layers.past) || [];

    /** @param {string} name @returns {string} */
    function string(name) {
      return root.getAttribute('data-string-' + name) || '';
    }

    var on = false;
    var failed = false;
    var hourly = false;
    var moving = false;
    var shownDay = (mapRoot && mapRoot.getAttribute('data-shown-day')) || '';
    var selected = shownDay ? noonOf(shownDay) : '';
    /** @type {?Wind} */
    var wind = null;
    /** @type {?Promise<boolean>} */
    var loading = null;
    /** @type {?Weights} */
    var weights = null;
    /** @type {Object<number, number>} */
    var hourAt = {};
    /** @type {?Field} */
    var field = null;
    var fieldHour = '';
    /** @type {?number} */
    var frame = null;
    /** @type {Particle[]} */
    var particles = [];
    /** @type {any} */
    var attached = null;
    // How many times the canvas has been drawn on: a frame or a still.
    var drawn = 0;
    var context = canvas.getContext('2d');
    var strength = /** @type {?HTMLInputElement} */ (doc.querySelector('[data-storm-wind-strength]'));

    /**
     * Fade the particles to the slider's percentage (Hugo, 20 Dec 2026: the
     * wind can overpower the map). The whole canvas fades, so the trails keep
     * their brighter-where-stronger contrast.
     *
     * @param {number} percent
     */
    function setStrength(percent) {
      canvas.style.opacity = String(Math.min(100, Math.max(0, percent)) / 100);
    }

    if (strength) {
      var slider = /** @type {HTMLInputElement} */ (strength);
      try {
        var kept = self.localStorage.getItem(STRENGTH_KEY);
        if (kept !== null && kept !== '' && !isNaN(Number(kept))) slider.value = kept;
      } catch (error) {
        // Storage off: the slider's default stands.
      }
      setStrength(Number(slider.value));
      slider.addEventListener('input', function () {
        setStrength(Number(slider.value));
        try {
          self.localStorage.setItem(STRENGTH_KEY, slider.value);
        } catch (error) {
          // Private mode or storage off: the strength lasts this visit only.
        }
      });
    }

    /** @returns {any} the MapLibre map, once storm_map.js has made it */
    function getMap() {
      return /** @type {any} */ (self).pwaStormMap || null;
    }

    /** @returns {boolean} whether reduced motion is set */
    function reduced() {
      return typeof self.matchMedia === 'function' && self.matchMedia(REDUCED_MOTION).matches;
    }

    /** @type {?string} */
    var inkColour = null;

    /** @returns {string} the trails' colour: the light map surface's ink, read once */
    function ink() {
      if (inkColour !== null) return inkColour;
      var core = /** @type {any} */ (self).pwaStormMapCore;
      var light = (mapRoot && mapRoot.closest('.map-surface-light')) || mapRoot;
      if (core && light) inkColour = String(core.readColours(light)['text-1']);
      else inkColour = light ? self.getComputedStyle(light).color : '';
      return inkColour;
    }

    /** @param {string} text */
    function say(text) {
      if (status) status.textContent = text;
    }

    /** Size the canvas to its box, at a pixel ratio of 1. */
    function resize() {
      var width = canvas.clientWidth || canvas.width;
      var height = canvas.clientHeight || canvas.height;
      if (canvas.width !== width) canvas.width = width;
      if (canvas.height !== height) canvas.height = height;
    }

    /** Wipe the canvas. */
    function clear() {
      if (context) context.clearRect(0, 0, canvas.width, canvas.height);
    }

    /** Stop the loop. */
    function stop() {
      if (frame !== null) self.cancelAnimationFrame(frame);
      frame = null;
    }

    /** @returns {?Box} the view, clipped to the lattice */
    function viewBox() {
      var map = getMap();
      if (!map || !weights) return null;
      var grid = /** @type {Weights} */ (weights);
      var lattice = {
        west: grid.west,
        south: grid.south,
        east: grid.west + (grid.cols - 1) * grid.step,
        north: grid.south + (grid.rows - 1) * grid.step,
      };
      var view = typeof map.getBounds === 'function' ? map.getBounds() : null;
      if (!view) return lattice;
      var box = {
        west: Math.max(lattice.west, view.getWest()),
        south: Math.max(lattice.south, view.getSouth()),
        east: Math.min(lattice.east, view.getEast()),
        north: Math.min(lattice.north, view.getNorth()),
      };
      return box.west < box.east && box.south < box.north ? box : null;
    }

    /**
     * Degrees of longitude per px at the view's centre.
     *
     * @param {Box} box
     * @returns {number}
     */
    function degPerPx(box) {
      var map = getMap();
      var lat = (box.south + box.north) / 2;
      var lon = (box.west + box.east) / 2;
      var a = map.project([lon, lat]);
      var b = map.project([lon + 1, lat]);
      var px = Math.abs(b.x - a.x);
      return px > 0 ? 1 / px : 0;
    }

    /**
     * Put a particle somewhere in the box with wind.
     *
     * @param {Particle} particle
     * @param {Box} box
     * @param {boolean} stagger Start it at a random age, so they do not
     *     all respawn on one frame.
     */
    function spawn(particle, box, stagger) {
      var current = /** @type {Field} */ (field);
      for (var tries = 0; tries < 10; tries++) {
        var lon = box.west + Math.random() * (box.east - box.west);
        var lat = box.south + Math.random() * (box.north - box.south);
        if (sampleField(current, lon, lat)) {
          particle.lon = particle.prevLon = lon;
          particle.lat = particle.prevLat = lat;
          particle.age = stagger ? Math.floor(Math.random() * MAX_AGE) : 0;
          particle.speed = 0;
          return;
        }
      }
      // Nowhere found this time: it tries again next frame.
      particle.age = MAX_AGE;
    }

    /** Lay out a fresh set of particles over the view. */
    function reseed() {
      resize();
      particles = [];
      var box = viewBox();
      if (!box || !field || !field.any) return;
      var count = Math.min(
        MAX_PARTICLES,
        Math.round((canvas.width * canvas.height) / AREA_PER_PARTICLE),
      );
      for (var n = 0; n < count; n++) {
        /** @type {Particle} */
        var particle = { lon: 0, lat: 0, prevLon: 0, prevLat: 0, age: 0, speed: 0 };
        spawn(particle, box, true);
        particles.push(particle);
      }
    }

    /**
     * Stroke segments batched by opacity step.
     *
     * @param {Array<Array<number[]>>} lines Each line's projected points.
     * @param {number[]} speeds Each line's wind speed.
     */
    function strokeLines(lines, speeds) {
      if (!context) return;
      var ctx = /** @type {CanvasRenderingContext2D} */ (context);
      ctx.strokeStyle = ink();
      ctx.lineWidth = 1.5;
      ctx.lineCap = 'round';
      for (var level = 0; level < ALPHA_STEPS; level++) {
        var started = false;
        for (var n = 0; n < lines.length; n++) {
          var alpha = alphaFor(speeds[n]);
          var bucket = Math.min(ALPHA_STEPS - 1, Math.floor(((alpha - MIN_ALPHA) / (1 - MIN_ALPHA)) * ALPHA_STEPS));
          if (bucket !== level) continue;
          if (!started) {
            ctx.beginPath();
            started = true;
          }
          var line = lines[n];
          ctx.moveTo(line[0][0], line[0][1]);
          for (var p = 1; p < line.length; p++) ctx.lineTo(line[p][0], line[p][1]);
        }
        if (started) {
          ctx.globalAlpha = MIN_ALPHA + ((1 - MIN_ALPHA) * (level + 1)) / ALPHA_STEPS;
          ctx.stroke();
        }
      }
      ctx.globalAlpha = 1;
    }

    /** One animation frame: fade the trails, move and draw the particles. */
    function tick() {
      frame = null;
      if (!on || moving || reduced() || doc.visibilityState === 'hidden') return;
      var map = getMap();
      var box = viewBox();
      if (!map || !box || !field || !field.any || !context) return;
      var ctx = /** @type {CanvasRenderingContext2D} */ (context);
      var current = /** @type {Field} */ (field);
      var view = /** @type {Box} */ (box);
      // Dim what is there, so the trails fade.
      ctx.globalCompositeOperation = 'destination-in';
      ctx.fillStyle = 'rgba(0, 0, 0, ' + TRAIL_KEEP + ')';
      ctx.fillRect(0, 0, canvas.width, canvas.height);
      ctx.globalCompositeOperation = 'source-over';
      var degPerKmh = PX_PER_KMH * degPerPx(view);
      /** @type {Array<Array<number[]>>} */
      var lines = [];
      /** @type {number[]} */
      var speeds = [];
      particles.forEach(function (particle) {
        if (!stepParticle(particle, current, degPerKmh, view, MAX_AGE)) {
          spawn(particle, view, false);
          return;
        }
        var from = map.project([particle.prevLon, particle.prevLat]);
        var to = map.project([particle.lon, particle.lat]);
        lines.push([
          [from.x, from.y],
          [to.x, to.y],
        ]);
        speeds.push(particle.speed);
      });
      strokeLines(lines, speeds);
      drawn += 1;
      frame = self.requestAnimationFrame(tick);
    }

    /** Draw still streaks over the view, for reduced motion. */
    function still() {
      clear();
      var map = getMap();
      var box = viewBox();
      if (!on || moving || !map || !box || !field || !field.any) return;
      var current = /** @type {Field} */ (field);
      var view = /** @type {Box} */ (box);
      var perPx = degPerPx(view);
      if (!(perPx > 0)) return;
      var spacing = STILL.spacing * perPx;
      var degPerKmh = STILL.pxPerKmh * perPx;
      /** @type {Array<Array<number[]>>} */
      var lines = [];
      /** @type {number[]} */
      var speeds = [];
      for (var lat = view.south + spacing / 2; lat < view.north; lat += spacing) {
        for (var lon = view.west + spacing / 2; lon < view.east; lon += spacing) {
          /** @type {Particle} */
          var particle = { lon: lon, lat: lat, prevLon: lon, prevLat: lat, age: 0, speed: 0 };
          var first = map.project([lon, lat]);
          var line = [[first.x, first.y]];
          var speed = 0;
          for (var n = 0; n < STILL.steps; n++) {
            if (!stepParticle(particle, current, degPerKmh, view, STILL.steps + 1)) break;
            var at = map.project([particle.lon, particle.lat]);
            line.push([at.x, at.y]);
            speed = Math.max(speed, particle.speed);
          }
          if (line.length > 1) {
            lines.push(line);
            speeds.push(speed);
          }
        }
      }
      strokeLines(lines, speeds);
      drawn += 1;
    }

    /** Start the loop, unless it runs or must not. */
    function start() {
      if (frame !== null || !on || moving || reduced()) return;
      if (doc.visibilityState === 'hidden') return;
      if (!field || !field.any) return;
      frame = self.requestAnimationFrame(tick);
    }

    /** Hook the map's move and resize events, once per map. */
    function attach() {
      var map = getMap();
      if (!map || attached === map) return;
      attached = map;
      // A gesture may already be under way (the switch went on, or the wind
      // came in, mid-pan): start from the map's own state, not "still".
      moving = typeof map.isMoving === 'function' ? Boolean(map.isMoving()) : false;
      map.on('movestart', function () {
        moving = true;
        stop();
        clear();
      });
      map.on('moveend', function () {
        moving = false;
        if (!on) return;
        reseed();
        if (reduced()) still();
        else start();
      });
      map.on('resize', function () {
        resize();
        if (on && reduced()) still();
      });
    }

    /** Draw the selected hour, if the switch is on and the wind is in. */
    function refresh() {
      if (!on || !wind || !weights) return;
      var data = /** @type {Wind} */ (wind);
      if (selected !== fieldHour) {
        var at = hourAt[Date.parse(selected)];
        field =
          at === undefined
            ? fillField(weights, [], [], 0)
            : fillField(weights, data.u, data.v, at);
        fieldHour = selected;
        if (!particles.length || !field.any) reseed();
      }
      attach();
      if (!field || !field.any) {
        stop();
        clear();
        return;
      }
      if (reduced()) {
        stop();
        still();
      } else {
        if (!particles.length) reseed();
        start();
      }
    }

    /** Turn the switch off for good: a 404 or a failed fetch. */
    function disable() {
      failed = true;
      on = false;
      stop();
      clear();
      canvas.hidden = true;
      if (arrows) arrows.removeAttribute('hidden');
      toggle.checked = false;
      toggle.disabled = true;
      if (strength) strength.disabled = true;
      if (note) note.textContent = string('unavailable');
      say(string('unavailable'));
    }

    /** @returns {Promise<boolean>} whether the wind is in */
    function load() {
      if (wind) return Promise.resolve(true);
      if (failed) return Promise.resolve(false);
      if (!loading) {
        var url = root.getAttribute('data-wind-url') || '';
        loading = self
          .fetch(url, { credentials: 'same-origin', headers: { Accept: 'application/json' } })
          .then(function (response) {
            if (!response.ok) throw new Error('wind: ' + response.status);
            return response.json();
          })
          .then(function (payload) {
            var data = /** @type {Wind} */ (payload);
            var box = {
              west: (bounds ? bounds[0][0] : 0) - PAD,
              south: (bounds ? bounds[0][1] : 0) - PAD,
              east: (bounds ? bounds[1][0] : 0) + PAD,
              north: (bounds ? bounds[1][1] : 0) + PAD,
            };
            weights = buildWeights(data.points, box, STEP);
            data.times.forEach(function (time, at) {
              hourAt[Date.parse(time)] = at;
            });
            wind = data;
            return true;
          })
          .catch(function () {
            disable();
            return false;
          });
      }
      return /** @type {Promise<boolean>} */ (loading);
    }

    /**
     * Turn the particles on or off, as the switch does.
     *
     * @param {boolean} wanted
     * @returns {Promise<void>} once the wind is in and drawn, or refused
     */
    function setOn(wanted) {
      if (failed) return Promise.resolve();
      on = wanted;
      canvas.hidden = !on;
      if (arrows) arrows.toggleAttribute('hidden', on);
      if (strength) strength.disabled = !on;
      if (note) note.textContent = on ? string('on') : '';
      say(on ? string('on') : string('off'));
      if (!on) {
        stop();
        clear();
        particles = [];
        return Promise.resolve();
      }
      resize();
      // Hook the camera before the fetch, so a pan during it is seen.
      attach();
      return load().then(function () {
        refresh();
      });
    }

    toggle.addEventListener('change', function () {
      setOn(toggle.checked);
    });

    doc.addEventListener(HOUR_EVENT, function (event) {
      var detail = /** @type {CustomEvent} */ (event).detail;
      if (!detail || typeof detail.hour !== 'string') return;
      hourly = true;
      selected = detail.hour;
      refresh();
    });

    doc.addEventListener(SHOWN_EVENT, function (event) {
      var detail = /** @type {CustomEvent} */ (event).detail;
      if (!detail || !detail.day) return;
      // A picked day leaves the timeline's hour (Hugo, 20 Dec 2026: a pick
      // shows the day whole): the wind goes back to the day's noon, and a
      // past day, which has no hours, clears it.
      hourly = false;
      shownDay = detail.day;
      selected = noonOf(shownDay);
      refresh();
    });

    doc.addEventListener('visibilitychange', function () {
      if (doc.visibilityState === 'hidden') stop();
      else start();
    });

    if (typeof self.matchMedia === 'function') {
      var query = self.matchMedia(REDUCED_MOTION);
      var apply = function () {
        if (!on) return;
        stop();
        clear();
        if (query.matches) still();
        else {
          reseed();
          start();
        }
      };
      if (typeof query.addEventListener === 'function') query.addEventListener('change', apply);
      else if (typeof query.addListener === 'function') query.addListener(apply);
    }

    // The template renders the switch as the admin's Wind default sets it
    // (SNOW-1713; off unless staff turn it on), and a browser restoring a
    // form state may have changed it, so honour what it shows.
    if (toggle.checked) setOn(true);

    return {
      setOn: setOn,
      state: function () {
        return {
          on: on,
          failed: failed,
          hour: selected,
          hourly: hourly,
          looping: frame !== null,
          moving: moving,
          drawn: drawn,
          particles: particles.length,
          any: Boolean(field && field.any),
        };
      },
    };
  }

  self.pwaStormWind = Object.freeze({
    STRENGTH_KEY: STRENGTH_KEY,
    STEP: STEP,
    PAD: PAD,
    MAX_PARTICLES: MAX_PARTICLES,
    AREA_PER_PARTICLE: AREA_PER_PARTICLE,
    PX_PER_KMH: PX_PER_KMH,
    MAX_AGE: MAX_AGE,
    SHOWN_EVENT: SHOWN_EVENT,
    HOUR_EVENT: HOUR_EVENT,
    buildWeights: buildWeights,
    fillField: fillField,
    sampleField: sampleField,
    stepParticle: stepParticle,
    alphaFor: alphaFor,
    noonOf: noonOf,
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
