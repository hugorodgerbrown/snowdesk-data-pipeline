// @ts-check
/*
 * static/js/storm_point.js — tap a weather-map dot to see that point's
 * weather (SNOW-1709).
 *
 * The pointer is a hand over a dot (`storm-dots`, `storm-dots-hour`). A tap
 * on a dot opens #storm-point-sheet, the object sheet
 * templates/weather_site/_weather_map.html renders closed (body:
 * _point_sheet.html): top left of the map on a desktop, up from the foot on
 * a phone. A tap on another dot moves it there; a tap on empty map or the
 * sheet's × (data-action="storm-point-close") closes it. The camera never
 * moves.
 *
 * ## The heading and the rows
 *
 * The heading is the time the map shows: the timeline's hour once it has
 * dispatched `storm-timeline:hour` (storm_timeline.js HOUR_EVENT), else
 * 12:00 UTC of the shown day (the map root's data-shown-day, then each
 * `storm-days:shown`, which also ends the hour; and, before any hour, each
 * DAY_EVENT, as a run with no hours plays day by day). The rows are for
 * that time, in order: Location, Elevation, Snowfall, Wind @ 3,000 m,
 * Temperature, Freezing level. A row with no value for it is hidden, never
 * shown empty. The sheet stays open and in place through Play and a drag
 * of the timeline, and the rows follow.
 *
 *   - Location: the dot's own coordinates, two decimals and a hemisphere;
 *   - Snowfall: the dot's `cm` at that time: the hour's dots storm_map.js
 *     drew (`hourDots`), or the day's in #storm-map-layers; the tapped
 *     dot's own before either is found. "12 cm / 24 h";
 *   - Elevation, and at the time's hour Wind (16-point compass, where it
 *     blows FROM, and km/h), Temperature and Freezing level, from
 *     data-point-url (apps/weather_site/views.weather_point) with the dot's
 *     `&lon=&lat=`, fetched once per point and kept. A failed fetch leaves
 *     those rows hidden. A time the payload has no hour for (a past day)
 *     hides the hourly rows.
 *
 * On an older run (staff only) data-point-url is empty: nothing is fetched
 * and only Location and Snowfall show.
 *
 * ## The selection (AGENTS.md rules 7 and 8)
 *
 * While the sheet is open, storm_map.js's `selectPoint` draws the dot lit
 * and ringed, the other dots faded; closing restores them. A tapped dot is
 * snapped to the nearest drawn dot's coordinates, since MapLibre's rendered
 * features carry tile-rounded ones. sheet_leader.js draws the line from the
 * sheet's heading to `point()`.
 *
 * ## On a phone
 *
 * The sheet declares `peek,full` and opens at full. map_sheet.js's
 * bindDetents belongs to the main map (its camera padding, its root marks
 * and map.css's heights), so the rules come from sheet_detents_core.js
 * instead: a drag on the handle moves the sheet and settles one detent in
 * its direction (a flick's own), a drag down from peek closes it, and a
 * press on the handle steps to the next detent. PEEK is PEEK_PX tall; FULL
 * fits the content, up to the frame's 75%. Ignored from `sm` up.
 *
 * NO USER-FACING LITERALS: every word and format is read from
 * #storm-point-strings (pwaStrings); FALLBACK is the English used only
 * when it is missing.
 *
 * Markup contract:
 *   [data-storm-map]               the map root: data-shown-day, data-point-url.
 *   #storm-point-sheet             the sheet (hidden while closed; data-detents).
 *   #storm-point-title             the heading's text, in [data-storm-point-heading].
 *   [data-storm-point-row=<key>]   a row, its value in [data-storm-point-value].
 *   [data-sheet-handle]            the phone's drag handle.
 *   #storm-point-strings           the strings template.
 *   #storm-map-layers              the days' dots.
 *
 * ## Exports (frozen `window.pwaStormPoint`)
 *
 *   point()                        → the open sheet's [lon, lat], or null
 *   close()                        → closes the sheet, if open
 *   compass(degrees)               → a 16-point compass index, 0 = N
 *   noonOf(day)                    → that day's 12:00 UTC, ISO-8601
 *   rowValues(strings, facts, lang) → each row's text, or null
 *   init(doc)                      → the sheet's controller, or null
 */

(function () {
  'use strict';

  /** The event storm_days.js dispatches after a reader picks a day. */
  var SHOWN_EVENT = 'storm-days:shown';

  /** The event storm_timeline.js dispatches for each hour drawn. */
  var HOUR_EVENT = 'storm-timeline:hour';

  /** The event storm_days.js dispatches on the map root to show a day. */
  var DAY_EVENT = 'storm-map:day';

  /** Tailwind's `sm`: from here the sheet is the desktop panel, with no detents. */
  var DESKTOP_QUERY = '(min-width: 640px)';

  /** The phone's PEEK height, in px: map.css's --map-sheet-peek on the main map. */
  var PEEK_PX = 92;

  /** How far a press on the handle may move and still be a press, in px. */
  var PRESS_SLOP = 6;

  /** The dots' coordinate rounding (map_layers.COORD_DECIMALS). */
  var DECIMALS = 4;

  /** The rows, in the order the sheet shows them. */
  var ROWS = ['location', 'elevation', 'snowfall', 'wind', 'temperature', 'freezing'];

  /** The English, used only when #storm-point-strings is missing. */
  var FALLBACK = Object.freeze({
    hour: '%(day)s, %(hour)s UTC',
    location: '%(lat)s, %(lon)s',
    north: '%(value)s° N',
    south: '%(value)s° S',
    east: '%(value)s° E',
    west: '%(value)s° W',
    metres: '%(value)s m',
    snowfall: '%(cm)s cm / 24 h',
    wind: '%(direction)s %(kmh)s km/h',
    temperature: '%(value)s °C',
    'compass-0': 'N',
    'compass-1': 'NNE',
    'compass-2': 'NE',
    'compass-3': 'ENE',
    'compass-4': 'E',
    'compass-5': 'ESE',
    'compass-6': 'SE',
    'compass-7': 'SSE',
    'compass-8': 'S',
    'compass-9': 'SSW',
    'compass-10': 'SW',
    'compass-11': 'WSW',
    'compass-12': 'W',
    'compass-13': 'WNW',
    'compass-14': 'NW',
    'compass-15': 'NNW',
  });

  /**
   * @typedef {{lon: number, lat: number, elevation_m: ?number, times: string[],
   *     temperature_c: ?Array<?number>, freezing_level_m: ?Array<?number>,
   *     wind_kmh: ?Array<?number>, wind_from_deg: ?Array<?number>}} Payload
   * @typedef {{coords: number[], cm: ?number, payload: ?Payload, hour: string}} Facts
   */

  /**
   * Fill `%(name)s` placeholders by name.
   *
   * @param {string} template
   * @param {Object<string, string>} values
   * @returns {string}
   */
  function interpolate(template, values) {
    var strings = /** @type {any} */ (self).pwaStrings;
    if (strings && strings.interpolate) return strings.interpolate(template, values);
    return String(template).replace(/%\((\w+)\)s/g, function (match, name) {
      return Object.prototype.hasOwnProperty.call(values, name) ? values[name] : match;
    });
  }

  /**
   * @param {string} day YYYY-MM-DD.
   * @returns {string} That day's 12:00 UTC, as the payloads write hours.
   */
  function noonOf(day) {
    return day + 'T12:00:00+00:00';
  }

  /**
   * The 16-point compass point a direction falls in.
   *
   * @param {number} degrees Clockwise from north.
   * @returns {number} 0 for N, 1 for NNE, … 15 for NNW.
   */
  function compass(degrees) {
    var turned = ((degrees % 360) + 360) % 360;
    return Math.round(turned / 22.5) % 16;
  }

  /**
   * A point's key: its coordinates rounded as the dots are.
   *
   * @param {number[]} coords [lon, lat].
   * @returns {string}
   */
  function keyOf(coords) {
    return Number(coords[0]).toFixed(DECIMALS) + ',' + Number(coords[1]).toFixed(DECIMALS);
  }

  /**
   * A number in the page's language, a true minus sign for a negative.
   *
   * @param {number} value
   * @param {number} digits Fraction digits, at most and, with `fixed`, at least.
   * @param {string} lang
   * @param {boolean} [fixed]
   * @returns {string}
   */
  function number(value, digits, lang, fixed) {
    var options = { maximumFractionDigits: digits, minimumFractionDigits: fixed ? digits : 0 };
    var text;
    try {
      text = new Intl.NumberFormat(lang || undefined, options).format(value);
    } catch (_error) {
      text = new Intl.NumberFormat('en', options).format(value);
    }
    return text.replace(/^-/, '\u2212');
  }

  /**
   * One value of an hourly series at an hour, or null.
   *
   * @param {?Payload} payload
   * @param {string} name The series.
   * @param {number} at The hour's index in `times`, or -1.
   * @returns {?number}
   */
  function seriesAt(payload, name, at) {
    if (!payload || at < 0) return null;
    var series = /** @type {any} */ (payload)[name];
    if (!Array.isArray(series)) return null;
    var value = series[at];
    return typeof value === 'number' && isFinite(value) ? value : null;
  }

  /**
   * Each row's text for a point at a time, or null where it has no value.
   *
   * @param {Object<string, string>} strings From #storm-point-strings.
   * @param {Facts} facts The point's coordinates, its dot's `cm` at the
   *     time, its point.json payload (or null) and the time.
   * @param {string} lang The page's language.
   * @returns {Object<string, ?string>} By row key.
   */
  function rowValues(strings, facts, lang) {
    var lon = facts.coords[0];
    var lat = facts.coords[1];
    var payload = facts.payload;
    var at = payload && Array.isArray(payload.times) ? payload.times.indexOf(facts.hour) : -1;
    var kmh = seriesAt(payload, 'wind_kmh', at);
    var from = seriesAt(payload, 'wind_from_deg', at);
    var temperature = seriesAt(payload, 'temperature_c', at);
    var freezing = seriesAt(payload, 'freezing_level_m', at);
    var elevation = payload && typeof payload.elevation_m === 'number' ? payload.elevation_m : null;
    var cm = typeof facts.cm === 'number' && isFinite(facts.cm) ? facts.cm : null;
    return {
      location: interpolate(strings.location, {
        lat: interpolate(lat < 0 ? strings.south : strings.north, {
          value: number(Math.abs(lat), 2, lang, true),
        }),
        lon: interpolate(lon < 0 ? strings.west : strings.east, {
          value: number(Math.abs(lon), 2, lang, true),
        }),
      }),
      elevation:
        elevation === null
          ? null
          : interpolate(strings.metres, { value: number(Math.round(elevation), 0, lang) }),
      snowfall:
        cm === null ? null : interpolate(strings.snowfall, { cm: number(cm, cm < 1 ? 1 : 0, lang) }),
      wind:
        kmh === null || from === null
          ? null
          : interpolate(strings.wind, {
            direction: strings['compass-' + compass(from)],
            kmh: number(Math.round(kmh), 0, lang),
          }),
      temperature:
        temperature === null
          ? null
          : interpolate(strings.temperature, { value: number(Math.round(temperature), 0, lang) }),
      freezing:
        freezing === null
          ? null
          : interpolate(strings.metres, { value: number(Math.round(freezing), 0, lang) }),
    };
  }

  /**
   * Read a json_script payload.
   *
   * @param {Document} doc
   * @param {string} id
   * @returns {any}
   */
  function readJson(doc, id) {
    var el = doc.getElementById(id);
    if (!el) return null;
    try {
      return JSON.parse(el.textContent || '');
    } catch (_error) {
      return null;
    }
  }

  /** The controller init made, for point() and close(). @type {?any} */
  var current = null;

  /**
   * Wire the point sheet to the map.
   *
   * @param {Document} doc
   * @returns {?{open: function(any): void, close: function(): void,
   *     point: function(): ?Array<number>, refresh: function(): void,
   *     setDetent: function(string): void}} Null without the sheet or the map.
   */
  function init(doc) {
    var root = /** @type {?HTMLElement} */ (doc.querySelector('[data-storm-map]'));
    var sheet = /** @type {?HTMLElement} */ (doc.getElementById('storm-point-sheet'));
    var map = /** @type {any} */ (self).pwaStormMap;
    var core = /** @type {any} */ (self).pwaStormMapCore;
    if (!root || !sheet || !map || !core) return null;
    var mapRoot = root;
    var el = sheet;
    var pointUrl = root.getAttribute('data-point-url') || '';
    var stringsApi = /** @type {any} */ (self).pwaStrings;
    /** @type {Object<string, string>} */
    var strings = stringsApi
      ? stringsApi.read('storm-point-strings', FALLBACK, doc)
      : Object.assign({}, FALLBACK);
    var lang = (doc.documentElement && doc.documentElement.lang) || 'en';
    var title = doc.getElementById('storm-point-title');
    var layers = readJson(doc, 'storm-map-layers');
    /** @type {Array<any>} */
    var dayDots = (layers && layers.dots && layers.dots.features) || [];
    var dotLayers = [core.LAYERS.dots, core.LAYERS.dotsHour];

    var hourly = false;
    var shownDay = root.getAttribute('data-shown-day') || '';
    var hour = shownDay ? noonOf(shownDay) : '';
    /** @type {?{key: string, coords: number[], tapped: any}} */
    var selected = null;
    /** Each fetched point's payload (null for a failed fetch), by key. */
    /** @type {Object<string, ?Payload>} */
    var payloads = {};
    /** @type {Object<string, Promise<void>>} */
    var loading = {};
    /** The day's dots by `day|key`, built on first use. @type {?Object<string, any>} */
    var dayIndex = null;

    /**
     * The drawn dot at a point now: the hour's in hourly mode, else the
     * shown day's.
     *
     * @param {string} key
     * @returns {?any} The feature, or null.
     */
    function dotNow(key) {
      if (core.isHourly(map)) {
        var collection = core.hourDots(map);
        var features = (collection && collection.features) || [];
        for (var i = 0; i < features.length; i += 1) {
          if (keyOf(features[i].geometry.coordinates) === key) return features[i];
        }
        return null;
      }
      if (!dayIndex) {
        var index = /** @type {Object<string, any>} */ ({});
        dayDots.forEach(function (feature) {
          index[feature.properties.day + '|' + keyOf(feature.geometry.coordinates)] = feature;
        });
        dayIndex = index;
      }
      return dayIndex[shownDay + '|' + key] || null;
    }

    /**
     * The drawn dot nearest a tapped one, so its coordinates are the
     * source's, not the tile's.
     *
     * @param {any} tapped The rendered feature.
     * @returns {any} The nearest drawn dot, or the tapped one.
     */
    function snap(tapped) {
      var at = tapped.geometry.coordinates;
      var collection = core.isHourly(map) ? core.hourDots(map) : null;
      var candidates = collection
        ? collection.features || []
        : dayDots.filter(function (feature) { return feature.properties.day === shownDay; });
      var best = tapped;
      var bestDistance = Infinity;
      candidates.forEach(function (/** @type {any} */ feature) {
        var c = feature.geometry.coordinates;
        var distance = Math.pow(c[0] - at[0], 2) + Math.pow(c[1] - at[1], 2);
        if (distance < bestDistance) {
          best = feature;
          bestDistance = distance;
        }
      });
      return best;
    }

    /** Write the heading and the rows for the selected point at the time. */
    function refresh() {
      if (!selected) return;
      var day = hour.slice(0, 10);
      if (title) {
        title.textContent = interpolate(strings.hour, {
          day: strings['day-' + day] || day,
          hour: hour.slice(11, 16),
        });
      }
      var dot = dotNow(selected.key);
      var shown = dot || selected.tapped;
      var cm = shown && shown.properties ? Number(shown.properties.cm) : null;
      var values = rowValues(
        strings,
        { coords: selected.coords, cm: cm, payload: payloads[selected.key] || null, hour: hour },
        lang,
      );
      ROWS.forEach(function (key) {
        var row = el.querySelector('[data-storm-point-row="' + key + '"]');
        if (!row) return;
        var value = values[key];
        // Only what the dot carries on an older run (no point URL).
        if (!pointUrl && key !== 'location' && key !== 'snowfall') value = null;
        var cell = row.querySelector('[data-storm-point-value]');
        if (cell) cell.textContent = value || '';
        row.toggleAttribute('hidden', !value);
      });
      core.selectPoint(map, {
        type: 'Feature',
        geometry: { type: 'Point', coordinates: selected.coords },
        properties: Object.assign({}, shown && shown.properties),
      });
    }

    /**
     * Fetch a point's payload once, then redraw if it is still selected.
     *
     * @param {string} key
     * @param {number[]} coords
     */
    function load(key, coords) {
      if (!pointUrl || key in payloads || key in loading) return;
      var url = pointUrl + '&lon=' + coords[0] + '&lat=' + coords[1];
      loading[key] = self
        .fetch(url, { credentials: 'same-origin', headers: { Accept: 'application/json' } })
        .then(function (response) {
          if (!response.ok) throw new Error('point: ' + response.status);
          return response.json();
        })
        .then(function (payload) {
          payloads[key] = /** @type {Payload} */ (payload);
        })
        .catch(function () {
          payloads[key] = null;
        })
        .then(function () {
          delete loading[key];
          if (selected && selected.key === key) refresh();
        });
    }

    // ---- phone detents ----

    var detentsCore = /** @type {any} */ (self).pwaSheetDetentsCore;
    /** @type {string[]} */
    var detents = detentsCore ? detentsCore.parseDetents(el.getAttribute('data-detents')) : [];
    var handle = /** @type {?HTMLElement} */ (el.querySelector('[data-sheet-handle]'));
    /** @type {?string} */
    var detent = null;
    /** @type {?{id: number, y: number, height: number, start: ?string, moved: boolean,
     *     samples: Array<{t: number, h: number}>}} */
    var drag = null;
    var swallowClick = false;

    /** @returns {boolean} Whether the sheet is the phone's. */
    function isPhone() {
      if (typeof self.matchMedia !== 'function') return true;
      return !self.matchMedia(DESKTOP_QUERY).matches;
    }

    /** Drop every detent mark and height: the desktop panel, or closed. */
    function clearDetent() {
      detent = null;
      el.removeAttribute('data-detent');
      el.style.height = '';
      el.style.overflowY = '';
    }

    /**
     * Rest the phone sheet at a detent.
     *
     * @param {string} name `peek` or `full`.
     */
    function setDetent(name) {
      detent = name;
      el.setAttribute('data-detent', name);
      el.style.height = name === 'peek' ? PEEK_PX + 'px' : '';
      el.style.overflowY = name === 'peek' ? 'hidden' : '';
    }

    /** @returns {number} FULL's height: the content, up to the frame's cap. */
    function fullHeight() {
      var kept = el.style.height;
      el.style.height = '';
      var height = el.getBoundingClientRect().height;
      el.style.height = kept;
      return Math.max(height, PEEK_PX);
    }

    if (handle && detentsCore && detents.length) {
      var grip = handle;
      // map.css gives the main map's handles touch-action: none; this page
      // has no map.css, and without it a touch drag scrolls the page and
      // cancels the pointer before it reaches a detent.
      grip.style.touchAction = 'none';
      grip.addEventListener('pointerdown', function (event) {
        if (!isPhone() || !detent) return;
        drag = {
          id: event.pointerId,
          y: event.clientY,
          height: el.getBoundingClientRect().height,
          start: detent,
          moved: false,
          samples: [{ t: event.timeStamp, h: el.getBoundingClientRect().height }],
        };
        if (grip.setPointerCapture) {
          try {
            grip.setPointerCapture(event.pointerId);
          } catch (_error) {
            // A synthetic pointer has nothing to capture.
          }
        }
      });
      grip.addEventListener('pointermove', function (event) {
        if (!drag || event.pointerId !== drag.id) return;
        var dy = drag.y - event.clientY;
        if (Math.abs(dy) > PRESS_SLOP) drag.moved = true;
        if (!drag.moved) return;
        var height = detentsCore.clampHeight(drag.height + dy, fullHeight());
        el.style.height = height + 'px';
        drag.samples.push({ t: event.timeStamp, h: height });
        if (drag.samples.length > 4) drag.samples.shift();
      });
      var release = function (/** @type {PointerEvent} */ event) {
        if (!drag || event.pointerId !== drag.id) return;
        var ended = drag;
        drag = null;
        if (!ended.moved) return;
        swallowClick = true;
        var height = el.getBoundingClientRect().height;
        var first = ended.samples[0];
        var last = ended.samples[ended.samples.length - 1];
        var span = last.t - first.t;
        var landed = detentsCore.settle({
          detents: detents,
          heights: { peek: PEEK_PX, half: PEEK_PX, full: fullHeight() },
          height: height,
          velocity: span > 0 ? (last.h - first.h) / span : 0,
          start: ended.start,
          startHeight: ended.height,
        });
        if (landed === 'close') close();
        else if (landed) setDetent(landed);
      };
      grip.addEventListener('pointerup', release);
      grip.addEventListener('pointercancel', release);
      // A press (a click, Enter or Space) steps to the next detent.
      grip.addEventListener('click', function () {
        if (swallowClick) {
          swallowClick = false;
          return;
        }
        if (!isPhone() || !detent) return;
        setDetent(detentsCore.nextDetent(detents, detent));
      });
    }

    // ---- open and close ----

    /**
     * Open the sheet on a tapped dot, or move it there.
     *
     * @param {any} feature The dot's feature.
     */
    function open(feature) {
      var dot = snap(feature);
      var coords = dot.geometry.coordinates.map(function (/** @type {number} */ value) {
        return Number(Number(value).toFixed(DECIMALS));
      });
      var key = keyOf(coords);
      selected = { key: key, coords: coords, tapped: dot };
      // On a phone the panels and this sheet share the map's foot: one
      // card at a time (AGENTS.md design rule 6).
      if (isPhone() && self.pwaStormPanels) self.pwaStormPanels.closeAll(doc, false);
      if (el.hasAttribute('hidden')) {
        el.removeAttribute('hidden');
        if (isPhone() && detentsCore && detents.length) {
          setDetent(detentsCore.initialDetent(detents, el.getAttribute('data-detent-initial')));
        } else {
          clearDetent();
        }
      }
      refresh();
      load(key, coords);
      doc.dispatchEvent(new CustomEvent('snowdesk:sheet-leader-point'));
    }

    /** Close the sheet and restore every dot. */
    function close() {
      if (!selected && el.hasAttribute('hidden')) return;
      selected = null;
      el.setAttribute('hidden', '');
      clearDetent();
      core.selectPoint(map, null);
    }

    map.on('click', function (/** @type {any} */ event) {
      var ids = dotLayers.filter(function (id) { return map.getLayer(id); });
      var hits = ids.length ? map.queryRenderedFeatures(event.point, { layers: ids }) : [];
      if (hits && hits.length) open(hits[0]);
      else close();
    });
    dotLayers.forEach(function (id) {
      map.on('mouseenter', id, function () {
        map.getCanvas().style.cursor = 'pointer';
      });
      map.on('mouseleave', id, function () {
        map.getCanvas().style.cursor = '';
      });
    });

    el.addEventListener('click', function (event) {
      var target = /** @type {?Element} */ (event.target);
      if (target && target.closest && target.closest('[data-action="storm-point-close"]')) close();
    });
    doc.addEventListener('keydown', function (event) {
      if (event.key === 'Escape') close();
    });
    // A Layers or Map key roundel opens its panel at the map's foot on a
    // phone, where this sheet sits too: close the sheet first.
    doc.addEventListener('click', function (event) {
      var target = /** @type {?Element} */ (event.target);
      if (!isPhone() || !target || !target.closest) return;
      if (target.closest('[data-storm-panel-toggle]')) close();
    });

    doc.addEventListener(HOUR_EVENT, function (event) {
      var detail = /** @type {CustomEvent} */ (event).detail;
      if (!detail || typeof detail.hour !== 'string') return;
      hourly = true;
      hour = detail.hour;
      // The timeline dispatches before it draws the hour's dots: read
      // them once it has.
      Promise.resolve().then(refresh);
    });
    doc.addEventListener(SHOWN_EVENT, function (event) {
      var detail = /** @type {CustomEvent} */ (event).detail;
      if (!detail || !detail.day) return;
      hourly = false;
      shownDay = detail.day;
      hour = noonOf(shownDay);
      // The timeline leaves hourly mode in its own listener for this event,
      // which may run after this one: read the dots once it has.
      Promise.resolve().then(refresh);
    });
    mapRoot.addEventListener(DAY_EVENT, function (event) {
      var detail = /** @type {CustomEvent} */ (event).detail;
      if (!detail || !detail.day || hourly) return;
      shownDay = detail.day;
      hour = noonOf(shownDay);
      refresh();
    });

    current = {
      open: open,
      close: close,
      point: function () {
        return selected ? selected.coords.slice() : null;
      },
      refresh: refresh,
      setDetent: setDetent,
    };
    return current;
  }

  window.pwaStormPoint = Object.freeze({
    point: function () {
      return current ? current.point() : null;
    },
    close: function () {
      if (current) current.close();
    },
    compass: compass,
    noonOf: noonOf,
    rowValues: rowValues,
    FALLBACK: FALLBACK,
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
