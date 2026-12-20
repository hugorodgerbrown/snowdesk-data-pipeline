// @ts-check
/*
 * static/js/storm_timeline.js — play the weather page's map hour by hour
 * (SNOW-1693).
 *
 * Under the map, on the latest complete run, templates/weather_site/
 * _weather_map.html renders the timeline: a Play/Pause icon button, a scrubber
 * over every hour of the run (0 is the run day's 00:00 UTC), the hour's
 * label and a polite live region. The page opens in daily mode, as without
 * it: the shown day's whole-day dots and fronts, the scrubber in the
 * middle of that day (DAY_MIDDLE) and the label "<day>, whole day".
 *
 * ## The first use switches to hours
 *
 * The first Play (or a call to `scrub`) fetches `data-timeline-url`
 * (apps/weather_site/views.weather_hours): one axis of hours, each grid
 * point's position and its rolling 24-hour snowfall at every hour, in
 * hundredths of a cm. Then every hour shown hands the map
 * (`self.pwaStormMapCore.showHour`) that hour's dots, coloured by the
 * thresholds in #storm-timeline-bands (map_layers.band_scale) and sorted
 * snowier last, as map_layers.dots sorts a day's, and the latest front
 * snapshot at or before the hour (none before the first). Each dot carries
 * the payload's `rain` for the hour (SNOW-1697): true where the same 24-hour
 * window rains at the point's height, so storm_map.js rings it. A 404 (a newer
 * run replaced the page's, or too few points hold its hours) or a failed
 * fetch disables the controls and leaves the day markers working.
 *
 * ## The wash (SNOW-1696, Beta)
 *
 * The payload's `warming` is each point's 850 hPa change over the front
 * detector's step, in tenths of a °C, and `delta_tenths` its threshold.
 * Each hour also hands showHour its wash (`washFeatures`): a point per
 * change of at least WASH_START of the threshold, with its `sign` and a
 * `strength` rising from 0 there to 1 at the threshold. Hourly mode shows
 * the wash's key row ([data-storm-wash-key]); it stays hidden in daily mode
 * and after a failed fetch. With reduced motion there is no Play, so the
 * wash changes only on a scrub.
 *
 * ## Days follow the hour
 *
 * When the hour crosses midnight the page's day-based parts follow it
 * through `self.pwaStormDays.show(day, {replace: true})` (storm_days.js),
 * once per crossing; it names the day in the current history entry, so
 * playback adds no entries to Back. A day marker, a snowfall table heading
 * or Back reaches this module as `storm-days:shown`: playback pauses, the
 * map goes back to daily mode (`pwaStormMapCore.leaveHours`) and shows that
 * day whole, and the cursor rests in the middle of the day (DAY_MIDDLE),
 * under its marker.
 *
 * ## A drag snaps to days (Hugo, 20 Dec 2026)
 *
 * Moving the scrubber by hand does not scrub hours: the cursor snaps to
 * the middle of the day it is in, and that day shows whole, as a day
 * marker's click shows it: `pwaStormDays.show(day, {replace: true})`, then
 * SHOWN_EVENT, which this module and the Wind switch hear. Nothing is fetched. Only Play steps through the hours;
 * the module's `scrub()` is kept for the console and the tests.
 *
 * ## Off the axis: a past day (SNOW-1698)
 *
 * The page may show days before the run, whose hours are not kept. A
 * `storm-days:shown` for a day not on the axis first advances the
 * generation, so a Play or scrub still waiting on the hours cannot
 * overwrite that pick, then pauses, drops back to daily mode (storm_map.js
 * leaves the hour on its own) and sets `offAxis`: Play and the scrubber are
 * disabled and the label is `data-string-past` ("Hours are not kept for
 * past days."). `offAxis` is apart from `failed`, which a 404 or a failed
 * fetch sets for good: a run day clears `offAxis` and turns the controls
 * back on, unless the fetch failed, when they stay off and say so. A page
 * opened on a past day (the root's `data-timeline-past`) starts off the
 * axis. Playback never leaves the run's days: the hour is clamped to the
 * axis.
 *
 * ## The hour event (SNOW-1695)
 *
 * Every hour drawn in hourly mode dispatches HOUR_EVENT on the document,
 * `detail` `{index, hour}` (the hour's index and its ISO-8601 UTC time),
 * while playing or scrubbing, so the Wind switch (storm_wind.js) draws
 * that hour's wind. Daily mode dispatches nothing.
 *
 * ## Playback
 *
 * Play steps one hour every HOUR_MS on requestAnimationFrame and stops on
 * the last hour; from daily mode it starts at the shown day's 00:00, and
 * from the last hour at the first. Pause stops where it is; so does a
 * hidden tab and a day jump. With reduced motion set (and when it changes)
 * Play is hidden and the loop cancelled; the scrubber and day markers still
 * work.
 *
 * The button is a glyph, not a word (Hugo, 20 Dec 2026): it shows the
 * play glyph and is labelled `data-string-play`, or while playing the
 * pause glyph and `data-string-pause`, both as its aria-label and title.
 * Its `data-playing` attribute is set while playing.
 *
 * NO USER-FACING LITERALS: every word comes from the root's data-string-*
 * attributes and #storm-timeline-days, rendered by the template.
 *
 * Markup contract:
 *   [data-storm-timeline]          the root; data-timeline-url and the
 *                                  data-string-* labels (play, pause,
 *                                  hour, since, whole-day, unavailable,
 *                                  past); data-timeline-past when the page
 *                                  opens on a past day.
 *   [data-action="storm-timeline-play"]  the Play/Pause icon button,
 *                                  holding the two glyphs below.
 *   [data-storm-timeline-glyph="play"|"pause"]  each glyph's wrapper; the
 *                                  one not in use is hidden.
 *   [data-storm-timeline-range]    the scrubber, 0 to the last hour.
 *   [data-storm-timeline-label]    the hour's label.
 *   [data-storm-timeline-status]   the polite live region.
 *   #storm-timeline-bands          {dry_below, dry, bands: [{high, key}]}.
 *   #storm-timeline-days           each day's label, by YYYY-MM-DD.
 *   #storm-map-layers              its fronts' `at`, the snapshot times.
 *   [data-storm-wash-key]          the wash's key row, hidden until hourly.
 *
 * ## Exports (frozen `self.pwaStormTimeline`)
 *
 *   HOUR_MS, SHOWN_EVENT, HOUR_EVENT, WASH_START
 *   interpolate(template, values)  → `%(name)s` placeholders filled by name
 *   bandFor(hundredths, scale)     → a band token, as map_layers.band_for
 *   hourFeatures(payload, index, scale) → the hour's dots with `rain`, snowier last
 *   washFeatures(payload, index)   → the hour's wash: points with sign and strength
 *   snapshotTimes(fronts)          → the fronts' distinct `at`, earliest first
 *   latestSnapshotAt(times, hourIso) → the latest `at` at or before, or null
 *   rollingLabel(strings, days, hourIso, index) → the hour's label
 *   init(doc)                      → the timeline's controller, or null
 */

(function () {
  'use strict';

  /** How long each hour shows while playing, in ms. */
  var HOUR_MS = 500;

  /** How many hours each day holds on the axis. */
  var DAY_HOURS = 24;

  /**
   * Where the cursor rests on a day shown whole: its middle hour, so it
   * sits under the day's marker (Hugo, 20 Dec 2026). Decoration only: in
   * daily mode the map shows the whole day whatever the cursor's hour.
   */
  var DAY_MIDDLE = 12;

  /** The event storm_days.js dispatches after a reader shows a day. */
  var SHOWN_EVENT = 'storm-days:shown';

  /** The event dispatched on the document for each hour drawn in hourly mode. */
  var HOUR_EVENT = 'storm-timeline:hour';

  /**
   * The share of the front detector's threshold where the wash starts: a
   * change under it draws nothing, one at the threshold draws fully.
   */
  var WASH_START = 0.5;

  /** The media query that turns playback off. */
  var REDUCED_MOTION = '(prefers-reduced-motion: reduce)';

  /**
   * @typedef {{dry_below: number, dry: string, bands: Array<{high: ?number, key: string}>}} BandScale
   * @typedef {{run: string, times: string[], snapshots?: string[], points: number[][],
   *     snow: number[][], warming?: number[][], delta_tenths?: number,
   *     rain?: string[]}} Hours
   * @typedef {{play: string, pause: string, hour: string, since: string,
   *     wholeDay: string, unavailable: string, past: string}} Strings
   */

  /**
   * Fill `%(name)s` placeholders by name.
   *
   * @param {string} template
   * @param {Object<string, string>} values
   * @returns {string}
   */
  function interpolate(template, values) {
    return template.replace(/%\((\w+)\)s/g, function (match, name) {
      return Object.prototype.hasOwnProperty.call(values, name) ? values[name] : match;
    });
  }

  /**
   * The band a snowfall falls in, as map_layers.band_for gives it.
   *
   * @param {number} hundredths The snowfall, in hundredths of a cm.
   * @param {BandScale} scale From #storm-timeline-bands.
   * @returns {string} The band's token.
   */
  function bandFor(hundredths, scale) {
    var cm = hundredths / 100;
    if (cm < scale.dry_below) return scale.dry;
    for (var i = 0; i < scale.bands.length; i++) {
      var band = scale.bands[i];
      if (band.high === null || cm < band.high) return band.key;
    }
    return scale.bands[scale.bands.length - 1].key;
  }

  /**
   * Round hundredths of a cm to tenths as Python's ``round(cm, 1)`` does
   * for map_layers.dots, so an hour's ``cm`` matches the day's: the nearest
   * tenth of the float's exact value, and an exact tie (only ``x.x25`` and
   * ``x.x75``, which a float holds exactly) to the even tenth.
   *
   * @param {number} hundredths The snow, in integer hundredths of a cm.
   * @returns {number} The snow in cm, to one decimal place.
   */
  function tenthsLikePython(hundredths) {
    if (Math.abs(hundredths) % 50 === 25) {
      var down = Math.floor(hundredths / 10);
      return (down % 2 === 0 ? down : down + 1) / 10;
    }
    return Number((hundredths / 100).toFixed(1));
  }

  /**
   * One hour's dots, as map_layers.dots draws a day's: a point each with
   * its `band`, `cm` (1 dp) and `rain` (its `"1"` in the payload's `rain`
   * for the hour; false with none), the snowier last so they draw on top;
   * equal ones keep the payload's order. Each point's rain is read before
   * the sort, so it moves with its point.
   *
   * @param {Hours} payload The fetched hours.
   * @param {number} index The hour, from 0.
   * @param {BandScale} scale From #storm-timeline-bands.
   * @returns {{type: string, features: Array<any>}} A FeatureCollection.
   */
  function hourFeatures(payload, index, scale) {
    var rain = payload.rain || [];
    var drawn = payload.points.map(function (point, at) {
      return {
        at: at,
        point: point,
        hundredths: payload.snow[at][index] || 0,
        rain: Boolean(rain[at]) && rain[at].charAt(index) === '1',
      };
    });
    drawn.sort(function (a, b) {
      return a.hundredths - b.hundredths || a.at - b.at;
    });
    return {
      type: 'FeatureCollection',
      features: drawn.map(function (each) {
        return {
          type: 'Feature',
          geometry: { type: 'Point', coordinates: each.point },
          properties: {
            band: bandFor(each.hundredths, scale),
            cm: tenthsLikePython(each.hundredths),
            rain: each.rain,
          },
        };
      }),
    };
  }

  /**
   * One hour's wash: a point for each change of at least WASH_START of the
   * detector's threshold, with its `sign` (1 warming, -1 cooling) and a
   * `strength` from 0 there to 1 at the threshold and beyond. Empty when
   * the payload has no `warming` or threshold.
   *
   * @param {Hours} payload The fetched hours.
   * @param {number} index The hour, from 0.
   * @returns {{type: string, features: Array<any>}} A FeatureCollection.
   */
  function washFeatures(payload, index) {
    /** @type {Array<any>} */
    var features = [];
    var delta = Number(payload && payload.delta_tenths);
    var given = payload && payload.warming;
    if (!(delta > 0) || !Array.isArray(given)) {
      return { type: 'FeatureCollection', features: features };
    }
    var warming = /** @type {number[][]} */ (given);
    payload.points.forEach(function (point, at) {
      var series = warming[at];
      var tenths = (series && Number(series[index])) || 0;
      var share = Math.abs(tenths) / delta;
      if (share <= WASH_START) return;
      var strength = Math.min(1, (share - WASH_START) / (1 - WASH_START));
      features.push({
        type: 'Feature',
        geometry: { type: 'Point', coordinates: point },
        properties: { sign: tenths > 0 ? 1 : -1, strength: Math.round(strength * 100) / 100 },
      });
    });
    return { type: 'FeatureCollection', features: features };
  }

  /**
   * The fronts' snapshot times, each once, earliest first.
   *
   * @param {?{features?: Array<any>}} fronts From #storm-map-layers.
   * @returns {string[]} Their `at` values.
   */
  function snapshotTimes(fronts) {
    /** @type {Object<string, boolean>} */
    var seen = {};
    ((fronts && fronts.features) || []).forEach(function (feature) {
      var at = feature.properties && feature.properties.at;
      if (at) seen[at] = true;
    });
    return Object.keys(seen).sort(function (a, b) {
      return Date.parse(a) - Date.parse(b);
    });
  }

  /**
   * The latest snapshot at or before an hour.
   *
   * @param {string[]} times From snapshotTimes, earliest first.
   * @param {string} hourIso The hour, ISO-8601.
   * @returns {?string} Its `at`, or null before the first snapshot.
   */
  function latestSnapshotAt(times, hourIso) {
    var hour = Date.parse(hourIso);
    /** @type {?string} */
    var found = null;
    times.forEach(function (at) {
      if (Date.parse(at) <= hour) found = at;
    });
    return found;
  }

  /**
   * An hour's label: its day and UTC time; on the run's first day, where
   * the window starts at 00:00, it says so.
   *
   * @param {Strings} strings The root's data-string-* labels.
   * @param {Object<string, string>} days Each day's label, by YYYY-MM-DD.
   * @param {string} hourIso The hour, ISO-8601 UTC.
   * @param {number} index The hour, from the run's 00:00.
   * @returns {string}
   */
  function rollingLabel(strings, days, hourIso, index) {
    var day = hourIso.slice(0, 10);
    var template = index < DAY_HOURS ? strings.since : strings.hour;
    return interpolate(template, { day: days[day] || day, hour: hourIso.slice(11, 16) });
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
   * Wire the timeline on the page.
   *
   * @param {Document} doc
   * @returns {?{play: function(): Promise<void>, pause: function(): void,
   *     scrub: function(number): Promise<void>,
   *     state: function(): {mode: string, index: number, playing: boolean, failed: boolean,
   *     offAxis: boolean}}}
   *     The controller, or null when the page has no timeline.
   */
  function init(doc) {
    var root = /** @type {?HTMLElement} */ (doc.querySelector('[data-storm-timeline]'));
    if (!root) return null;
    var timeline = /** @type {HTMLElement} */ (root);
    var button = /** @type {?HTMLButtonElement} */ (
      timeline.querySelector('[data-action="storm-timeline-play"]')
    );
    var range = /** @type {?HTMLInputElement} */ (
      timeline.querySelector('[data-storm-timeline-range]')
    );
    var label = timeline.querySelector('[data-storm-timeline-label]');
    var status = timeline.querySelector('[data-storm-timeline-status]');
    if (!button || !range) return null;
    var play = /** @type {HTMLButtonElement} */ (button);
    var scrubber = /** @type {HTMLInputElement} */ (range);
    var playGlyph = /** @type {?HTMLElement} */ (
      play.querySelector('[data-storm-timeline-glyph="play"]')
    );
    var pauseGlyph = /** @type {?HTMLElement} */ (
      play.querySelector('[data-storm-timeline-glyph="pause"]')
    );

    /** @param {string} name @returns {string} */
    function string(name) {
      return timeline.getAttribute('data-string-' + name) || '';
    }
    /** @type {Strings} */
    var strings = {
      play: string('play'),
      pause: string('pause'),
      hour: string('hour'),
      since: string('since'),
      wholeDay: string('whole-day'),
      unavailable: string('unavailable'),
      past: string('past'),
    };
    /** @type {BandScale} */
    var scale = readJson(doc, 'storm-timeline-bands') || { dry_below: 1, dry: 'snow-dry', bands: [] };
    /** @type {Object<string, string>} */
    var days = readJson(doc, 'storm-timeline-days') || {};
    var dayKeys = Object.keys(days).sort();
    var layers = readJson(doc, 'storm-map-layers');
    var snapshots = snapshotTimes(layers && layers.fronts);
    var mapRoot = doc.querySelector('[data-storm-map]');
    var washKey = /** @type {?HTMLElement} */ (doc.querySelector('[data-storm-wash-key]'));

    var mode = 'daily';
    var index = Number(scrubber.value) || 0;
    var last = Number(scrubber.max) || 0;
    var playing = false;
    var failed = false;
    // On a day off the axis, a past day (SNOW-1698); apart from `failed`.
    var offAxis = timeline.hasAttribute('data-timeline-past');
    /** @type {?Hours} */
    var hours = null;
    /** @type {?Promise<boolean>} */
    var loading = null;
    /** @type {?number} */
    var frame = null;
    /** @type {?number} */
    var since = null;
    // Bumped when the reader picks a day, so a Play or scrub still waiting
    // on the hours request is dropped rather than undoing that pick.
    var generation = 0;
    var shownDay =
      (mapRoot && mapRoot.getAttribute('data-shown-day')) ||
      dayKeys[Math.floor(index / DAY_HOURS)] ||
      '';

    /** @param {string} text */
    function setLabel(text) {
      if (label) label.textContent = text;
      scrubber.setAttribute('aria-valuetext', text);
    }

    /** Say the label in the live region, when the hour settles. */
    function announce() {
      if (status && label) status.textContent = label.textContent;
    }

    /** @param {number} hour @returns {string} the day the hour falls on */
    function dayOf(hour) {
      return dayKeys[Math.floor(hour / DAY_HOURS)] || '';
    }

    /** @returns {boolean} whether reduced motion is set */
    function reduced() {
      return typeof self.matchMedia === 'function' && self.matchMedia(REDUCED_MOTION).matches;
    }

    /** Turn Play and the scrubber off while failed or off the axis, else on. */
    function setControls() {
      var off = failed || offAxis;
      play.disabled = off;
      scrubber.disabled = off;
    }

    /** Turn the timeline off: a 404 or a failed fetch. */
    function disable() {
      failed = true;
      stop();
      setControls();
      // On a past day its note stays; the failure shows back on a run day.
      setLabel(offAxis ? strings.past : strings.unavailable);
      announce();
    }

    /**
     * Leave the axis for a day the hours do not reach, a past day: drop a
     * pending Play or scrub, pause, go back to daily mode and turn the
     * controls off with the not-kept note.
     *
     * @param {string} day The day, as YYYY-MM-DD.
     */
    function leaveAxis(day) {
      generation += 1;
      stop();
      mode = 'daily';
      offAxis = true;
      shownDay = day;
      setControls();
      setLabel(strings.past);
      announce();
    }

    /** @returns {Promise<boolean>} whether the hours are in */
    function load() {
      if (hours) return Promise.resolve(true);
      if (failed) return Promise.resolve(false);
      if (!loading) {
        var url = timeline.getAttribute('data-timeline-url') || '';
        loading = self
          .fetch(url, { credentials: 'same-origin', headers: { Accept: 'application/json' } })
          .then(function (response) {
            if (!response.ok) throw new Error('hours: ' + response.status);
            return response.json();
          })
          .then(function (payload) {
            hours = /** @type {Hours} */ (payload);
            // The detector's snapshot times, empty ones included, so a
            // front clears once a later snapshot finds none.
            if (hours && Array.isArray(hours.snapshots)) snapshots = hours.snapshots;
            return true;
          })
          .catch(function () {
            disable();
            return false;
          });
      }
      return /** @type {Promise<boolean>} */ (loading);
    }

    /** Draw the current hour: the map, the label and, past midnight, the day. */
    function render() {
      scrubber.value = String(index);
      if (mode !== 'hourly' || !hours) return;
      var hourIso = hours.times[index];
      doc.dispatchEvent(new CustomEvent(HOUR_EVENT, { detail: { index: index, hour: hourIso } }));
      var core = /** @type {any} */ (self).pwaStormMapCore;
      var map = /** @type {any} */ (self).pwaStormMap;
      if (core && map) {
        core.showHour(
          map,
          hourFeatures(hours, index, scale),
          latestSnapshotAt(snapshots, hourIso),
          washFeatures(hours, index),
        );
      }
      if (washKey) washKey.hidden = false;
      setLabel(rollingLabel(strings, days, hourIso, index));
      var day = dayOf(index);
      if (day && day !== shownDay) {
        shownDay = day;
        var stormDays = /** @type {any} */ (self).pwaStormDays;
        if (stormDays) stormDays.show(day, { replace: true });
      }
    }

    /** @param {number} hour */
    function setHour(hour) {
      index = Math.max(0, Math.min(last, hour));
      render();
    }

    /**
     * Show the button as Play or as Pause: its glyph, aria-label and title.
     *
     * @param {boolean} on Whether the timeline is playing.
     */
    function showPlaying(on) {
      var name = on ? strings.pause : strings.play;
      play.setAttribute('aria-label', name);
      play.setAttribute('title', name);
      play.toggleAttribute('data-playing', on);
      if (playGlyph) playGlyph.hidden = on;
      if (pauseGlyph) pauseGlyph.hidden = !on;
    }

    /** Stop the loop and show Play. */
    function stop() {
      playing = false;
      since = null;
      if (frame !== null) self.cancelAnimationFrame(frame);
      frame = null;
      showPlaying(false);
    }

    /** Pause where it is and say the hour. */
    function pause() {
      if (!playing) return;
      stop();
      announce();
    }

    /** @param {number} now The frame's time, in ms. */
    function step(now) {
      frame = null;
      if (!playing) return;
      if (since === null) since = now;
      if (now - since >= HOUR_MS) {
        since = now;
        setHour(index + 1);
        if (index >= last) {
          pause();
          return;
        }
      }
      frame = self.requestAnimationFrame(step);
    }

    /** @returns {Promise<void>} once playing, or refused */
    function start() {
      if (reduced() || failed || offAxis) return Promise.resolve();
      var asked = generation;
      return load().then(function (ok) {
        if (!ok || reduced() || playing || asked !== generation) return;
        if (mode === 'daily') {
          mode = 'hourly';
          index = Math.max(0, dayKeys.indexOf(shownDay)) * DAY_HOURS;
        } else if (index >= last) {
          index = 0;
        }
        render();
        playing = true;
        since = null;
        showPlaying(true);
        frame = self.requestAnimationFrame(step);
      });
    }

    /**
     * @param {number} hour
     * @returns {Promise<void>} once the hour is drawn
     */
    function scrub(hour) {
      if (offAxis) return Promise.resolve();
      var asked = generation;
      return load().then(function (ok) {
        if (!ok || asked !== generation) return;
        mode = 'hourly';
        setHour(hour);
      });
    }

    play.addEventListener('click', function () {
      if (playing) pause();
      else start();
    });
    // A drag snaps to days (Hugo, 20 Dec 2026): the cursor settles in the
    // middle of the day it is in, which shows whole, as a day marker's
    // click would; only Play steps through the hours.
    scrubber.addEventListener('input', function () {
      if (offAxis) return;
      var at = Math.max(0, Math.min(dayKeys.length - 1, Math.floor(Number(scrubber.value) / DAY_HOURS)));
      var day = dayKeys[at];
      scrubber.value = String(at * DAY_HOURS + DAY_MIDDLE);
      if (!day || (day === shownDay && mode === 'daily' && !playing)) return;
      var stormDays = /** @type {any} */ (self).pwaStormDays;
      if (stormDays) stormDays.show(day, { replace: true });
      // As a day marker's click: this module picks the day from the event,
      // and the Wind switch (storm_wind.js) hears it too.
      doc.dispatchEvent(new CustomEvent(SHOWN_EVENT, { detail: { day: day } }));
    });
    // The keys step a day, not the track's hour: an hour's step would land
    // in the same day and the snap above would undo it (Codex, PR 2011).
    var DAY_KEYS = /** @type {Record<string, number>} */ ({
      ArrowRight: 1,
      ArrowUp: 1,
      PageUp: 1,
      ArrowLeft: -1,
      ArrowDown: -1,
      PageDown: -1,
    });
    scrubber.addEventListener('keydown', function (event) {
      if (offAxis || event.altKey || event.ctrlKey || event.metaKey) return;
      var at = Math.floor(Number(scrubber.value) / DAY_HOURS);
      var to;
      if (event.key === 'Home') to = 0;
      else if (event.key === 'End') to = dayKeys.length - 1;
      else if (event.key in DAY_KEYS) to = at + DAY_KEYS[event.key];
      else return;
      event.preventDefault();
      to = Math.max(0, Math.min(dayKeys.length - 1, to));
      scrubber.value = String(to * DAY_HOURS + DAY_MIDDLE);
      scrubber.dispatchEvent(new Event('input', { bubbles: true }));
    });
    scrubber.addEventListener('change', function () {
      if (mode === 'hourly') announce();
    });

    doc.addEventListener(SHOWN_EVENT, function (event) {
      if (!timeline.isConnected) return;
      var detail = /** @type {CustomEvent} */ (event).detail;
      var day = detail && detail.day;
      if (!day) return;
      pickDay(day);
    });

    /**
     * Show a picked day: back to daily mode, its whole day, the cursor in
     * the middle of the day (DAY_MIDDLE), under its marker. A day off the
     * axis (a past day) leaves it.
     *
     * @param {string} day The day, as YYYY-MM-DD.
     */
    function pickDay(day) {
      var at = dayKeys.indexOf(day);
      if (at < 0) {
        leaveAxis(day);
        return;
      }
      generation += 1;
      shownDay = day;
      pause();
      if (offAxis) {
        offAxis = false;
        setControls();
      }
      if (mode === 'hourly') {
        mode = 'daily';
        var core = /** @type {any} */ (self).pwaStormMapCore;
        var map = /** @type {any} */ (self).pwaStormMap;
        if (core && map) core.leaveHours(map, day);
        if (washKey) washKey.hidden = true;
      }
      index = at * DAY_HOURS + DAY_MIDDLE;
      render();
      setLabel(
        failed ? strings.unavailable : interpolate(strings.wholeDay, { day: days[day] || day }),
      );
      announce();
    }

    doc.addEventListener('visibilitychange', function () {
      if (timeline.isConnected && doc.visibilityState === 'hidden') pause();
    });

    if (offAxis) {
      setControls();
      setLabel(strings.past);
    }

    if (typeof self.matchMedia === 'function') {
      var query = self.matchMedia(REDUCED_MOTION);
      var apply = function () {
        play.hidden = query.matches;
        if (query.matches) pause();
      };
      apply();
      if (typeof query.addEventListener === 'function') query.addEventListener('change', apply);
      else if (typeof query.addListener === 'function') query.addListener(apply);
    }

    return {
      play: start,
      pause: pause,
      scrub: scrub,
      state: function () {
        return { mode: mode, index: index, playing: playing, failed: failed, offAxis: offAxis };
      },
    };
  }

  self.pwaStormTimeline = Object.freeze({
    HOUR_MS: HOUR_MS,
    SHOWN_EVENT: SHOWN_EVENT,
    HOUR_EVENT: HOUR_EVENT,
    WASH_START: WASH_START,
    interpolate: interpolate,
    bandFor: bandFor,
    hourFeatures: hourFeatures,
    washFeatures: washFeatures,
    tenthsLikePython: tenthsLikePython,
    snapshotTimes: snapshotTimes,
    latestSnapshotAt: latestSnapshotAt,
    rollingLabel: rollingLabel,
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
