// @ts-check
/*
 * static/js/storm_air.js — the weather map's air-change wash (SNOW-1708).
 *
 * Where the timeline is offered, templates/weather_site/_layers_panel.html
 * renders a "Warmer or colder air" switch (#storm-layer-air, on by
 * default). storm_map.js owns the switch's state: it is the "air" group of
 * LAYER_GROUPS, so storm_map.js shows and hides the wash's layer and keeps
 * the choice in localStorage with the region switches. This module feeds
 * that layer: while the switch is on it fetches `data-air-url`
 * (apps/weather_site/views.weather_air) once, builds the selected hour's
 * points and hands them to `pwaStormMapCore.setAir`. With the switch off
 * nothing is fetched.
 *
 * ## The data
 *
 * air.json holds the timeline's axis of hours, each grid point's
 * `[lon, lat]` and, per point and hour, the 850 hPa (about 1,500 m)
 * temperature less the same hour the day before, smoothed over its
 * neighbours, in integer tenths of °C (null where unknown), plus `start_c`
 * and `full_c`. A point whose change is above `start_c` either way is drawn,
 * red when warmer and blue when colder, at `strength` = how far it is from
 * `start_c` to `full_c`, capped at 1 (`features`). Smaller changes draw
 * nothing. A 404 or a failed fetch unticks and disables the switch, hides
 * the wash and says "not available"; it is never polled.
 *
 * ## Which hour
 *
 * As the wind (storm_wind.js): 12:00 UTC of the shown day at rest (the map
 * root's `data-shown-day`, then each `storm-days:shown`); during Play or a
 * scrub, each `storm-timeline:hour`'s hour, until a day is picked again.
 * A past day (SNOW-1698) has no hours, so its noon is off the axis and the
 * wash clears.
 *
 * NO USER-FACING LITERALS: the one word this module sets, "not available",
 * comes from the row's data-string-unavailable, rendered by the template.
 *
 * Markup contract:
 *   [data-storm-air]         the switch's row; data-air-url and
 *                            data-string-unavailable.
 *   #storm-layer-air         the switch (includes/_switch.html).
 *   [data-storm-air-note]    the visible note; replaced when unavailable.
 *   [data-storm-air-status]  the polite live region.
 *   [data-storm-map]         the map root; its data-shown-day.
 *
 * ## Exports (frozen `self.pwaStormAir`)
 *
 *   SHOWN_EVENT, HOUR_EVENT
 *   strength(tenths, startC, fullC) → 0 (nothing drawn) to 1
 *   features(air, at)               → the hour's FeatureCollection
 *   noonOf(day)                     → that day's 12:00 UTC, ISO-8601
 *   init(doc)                       → the switch's controller, or null
 */

(function () {
  'use strict';

  /** The event storm_days.js dispatches after a reader shows a day. */
  var SHOWN_EVENT = 'storm-days:shown';

  /** The event storm_timeline.js dispatches for each hour drawn in hourly mode. */
  var HOUR_EVENT = 'storm-timeline:hour';

  /**
   * @typedef {{run: string, times: string[], points: number[][],
   *     change: Array<Array<?number>>, start_c: number, full_c: number}} Air
   */

  /**
   * How strongly a change is drawn.
   *
   * @param {?number} tenths The change, in tenths of °C, or null.
   * @param {number} startC Where the wash starts, in °C.
   * @param {number} fullC Where it is full, in °C.
   * @returns {number} 0 when nothing is drawn, up to 1 at `fullC` or more.
   */
  function strength(tenths, startC, fullC) {
    if (tenths === null || tenths === undefined) return 0;
    var size = Math.abs(tenths) / 10;
    if (size <= startC) return 0;
    if (fullC <= startC) return 1;
    return Math.min(1, (size - startC) / (fullC - startC));
  }

  /**
   * The hour's wash: a point per grid point whose change shows.
   *
   * @param {Air} air The air.json payload.
   * @param {number} at The hour's index on the payload's axis.
   * @returns {{type: string, features: Array<any>}}
   */
  function features(air, at) {
    var out = [];
    for (var n = 0; n < air.points.length; n++) {
      var series = air.change[n] || [];
      var value = at >= 0 && at < series.length ? series[at] : null;
      var amount = strength(value, air.start_c, air.full_c);
      if (amount <= 0 || value === null) continue;
      out.push({
        type: 'Feature',
        properties: { warm: value > 0, strength: Math.round(amount * 100) / 100 },
        geometry: { type: 'Point', coordinates: air.points[n] },
      });
    }
    return { type: 'FeatureCollection', features: out };
  }

  /**
   * A day's 12:00 UTC.
   *
   * @param {string} day YYYY-MM-DD.
   * @returns {string} ISO-8601, as air.json's `times` are written.
   */
  function noonOf(day) {
    return day + 'T12:00:00+00:00';
  }

  /**
   * Wire the switch, if the page has one.
   *
   * @param {Document} doc
   * @returns {?{setOn: function(boolean): Promise<void>, state: function(): Object}}
   */
  function init(doc) {
    var found = /** @type {?HTMLElement} */ (doc.querySelector('[data-storm-air]'));
    var input = /** @type {?HTMLInputElement} */ (doc.getElementById('storm-layer-air'));
    if (!found || !input) return null;
    var root = /** @type {HTMLElement} */ (found);
    var toggle = /** @type {HTMLInputElement} */ (input);
    var note = root.querySelector('[data-storm-air-note]');
    var status = root.querySelector('[data-storm-air-status]');
    var mapRoot = doc.querySelector('[data-storm-map]');

    var on = false;
    var failed = false;
    var hourly = false;
    var shownDay = (mapRoot && mapRoot.getAttribute('data-shown-day')) || '';
    var selected = shownDay ? noonOf(shownDay) : '';
    /** @type {?Air} */
    var air = null;
    /** @type {?Promise<boolean>} */
    var loading = null;
    /** @type {Object<number, number>} */
    var hourAt = {};
    var count = 0;

    /** @returns {any} the storm map's core, once storm_map.js has run */
    function core() {
      return /** @type {any} */ (self).pwaStormMapCore || null;
    }

    /** @returns {any} the MapLibre map, once storm_map.js has made it */
    function getMap() {
      return /** @type {any} */ (self).pwaStormMap || null;
    }

    /**
     * Hand the wash to the map.
     *
     * @param {any} collection
     */
    function draw(collection) {
      var map = getMap();
      var api = core();
      count = collection.features.length;
      if (map && api) api.setAir(map, collection);
    }

    /** Draw the selected hour, if the switch is on and the data is in. */
    function refresh() {
      if (!on || !air) return;
      var at = hourAt[Date.parse(selected)];
      draw(
        at === undefined
          ? { type: 'FeatureCollection', features: [] }
          : features(/** @type {Air} */ (air), at),
      );
    }

    /** Turn the switch off for good: a 404 or a failed fetch. */
    function disable() {
      failed = true;
      on = false;
      draw({ type: 'FeatureCollection', features: [] });
      toggle.checked = false;
      toggle.disabled = true;
      // Hide the layer without a change event, so storm_map.js keeps the
      // reader's choice: a failed fetch is not a reader turning it off.
      var map = getMap();
      var api = core();
      if (map && api) api.setGroup(map, 'air', false);
      var text = root.getAttribute('data-string-unavailable') || '';
      if (note) note.textContent = text;
      if (status) status.textContent = text;
    }

    /** @returns {Promise<boolean>} whether the data is in */
    function load() {
      if (air) return Promise.resolve(true);
      if (failed) return Promise.resolve(false);
      if (!loading) {
        var url = root.getAttribute('data-air-url') || '';
        loading = self
          .fetch(url, { credentials: 'same-origin', headers: { Accept: 'application/json' } })
          .then(function (response) {
            if (!response.ok) throw new Error('air: ' + response.status);
            return response.json();
          })
          .then(function (payload) {
            var data = /** @type {Air} */ (payload);
            data.times.forEach(function (time, at) {
              hourAt[Date.parse(time)] = at;
            });
            air = data;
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
     * Follow the switch: fetch and draw when on.
     *
     * @param {boolean} wanted
     * @returns {Promise<void>} once the wash is drawn, or refused
     */
    function setOn(wanted) {
      if (failed) return Promise.resolve();
      on = wanted;
      if (!on) return Promise.resolve();
      return load().then(function () {
        refresh();
      });
    }

    toggle.addEventListener('change', function () {
      if (!failed) setOn(toggle.checked);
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
      // A picked day shows the day whole: back to its noon, as the wind does.
      hourly = false;
      shownDay = detail.day;
      selected = noonOf(shownDay);
      refresh();
    });

    // On by default; storm_map.js has already applied a kept "off".
    if (toggle.checked) setOn(true);

    return {
      setOn: setOn,
      state: function () {
        return {
          on: on,
          failed: failed,
          hour: selected,
          hourly: hourly,
          loaded: Boolean(air),
          points: count,
        };
      },
    };
  }

  self.pwaStormAir = Object.freeze({
    SHOWN_EVENT: SHOWN_EVENT,
    HOUR_EVENT: HOUR_EVENT,
    strength: strength,
    features: features,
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
