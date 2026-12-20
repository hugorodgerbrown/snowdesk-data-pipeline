// @ts-check
/*
 * static/js/storm_timeline.js — play the weather page's map hour by hour
 * (SNOW-1693).
 *
 * Under the map, on the latest complete run, templates/weather_site/
 * _weather_map.html renders the timeline: a Play/Pause icon button, a scrubber
 * over every hour of the run (0 is the run day's 00:00 UTC), the hour's
 * label and a polite live region. The page opens in daily mode, as without
 * it: the shown day's whole-day dots, the scrubber in the middle of
 * that day (DAY_MIDDLE) and the label for the whole day.
 *
 * ## The first use switches to hours
 *
 * The first Play (or a call to `scrub`) fetches `data-timeline-url`
 * (apps/weather_site/views.weather_hours): one axis of hours, each grid
 * point's position and its rolling 24-hour snowfall at every hour, in
 * hundredths of a cm. Then every hour shown hands the map
 * (`self.pwaStormMapCore.showHour`) that hour's dots, coloured by the
 * thresholds in #storm-timeline-bands (map_layers.band_scale) and sorted
 * snowier last, as map_layers.dots sorts a day's. Each dot carries
 * the payload's `rain` for the hour (SNOW-1697): true where the same 24-hour
 * window rains at the point's height, so storm_map.js rings it. A 404 (a newer
 * run replaced the page's, or too few points hold its hours) or a failed
 * fetch disables the controls and leaves the day markers working.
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
 * ## Day by day: a run with no hours (Hugo, 20 Dec 2026)
 *
 * The bar shows on every run. Where the run's hours are not kept (too
 * few grid points hold them, or an older run) the root carries
 * `data-timeline-days-only` and no `data-timeline-url`: nothing is
 * fetched, and Play steps one day every DAY_MS, from the shown day to
 * the last (from the last, to the first), showing each whole through
 * `pwaStormDays.show(day, {replace: true})`. The label stays the day.
 * A drag and the keys work as with hours.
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
 *                                  hour, whole-day, unavailable, past);
 *                                  data-timeline-days-only on a run
 *                                  with no hours (no URL then);
 *                                  data-timeline-past when the page
 *                                  opens on a past day.
 *   [data-action="storm-timeline-play"]  the Play/Pause icon button,
 *                                  holding the two glyphs below.
 *   [data-storm-timeline-glyph="play"|"pause"]  each glyph's wrapper; the
 *                                  one not in use is hidden.
 *   [data-storm-timeline-range]    the scrubber, 0 to the last hour.
 *   [data-storm-timeline-label]    the timeline's position: the day at
 *                                  rest, the day and hour while playing.
 *   [data-storm-timeline-track]    the track; holds the fill and the dots.
 *   [data-storm-timeline-fill]     the line's dark part, up to the knob.
 *   [data-day-link]                a day's dot in the track; data-passed
 *                                  once the knob is at or past its middle.
 *   [data-storm-timeline-status]   the polite live region.
 *   #storm-timeline-bands          {dry_below, dry, bands: [{high, key}]}.
 *   #storm-timeline-days           each day's label, by YYYY-MM-DD.
 *
 * ## Exports (frozen `self.pwaStormTimeline`)
 *
 *   HOUR_MS, DAY_MS, SHOWN_EVENT, HOUR_EVENT
 *   interpolate(template, values)  → `%(name)s` placeholders filled by name
 *   bandFor(hundredths, scale)     → a band token, as map_layers.band_for
 *   hourFeatures(payload, index, scale) → the hour's dots with `rain`, snowier last
 *   rollingLabel(strings, days, hourIso, index) → the hour's label
 *   init(doc)                      → the timeline's controller, or null
 */

(function () {
  'use strict';

  /** How long each hour shows while playing, in ms. */
  var HOUR_MS = 500;

  /** How long each day shows while playing a run with no hours, in ms. */
  var DAY_MS = 1000;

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

  /** The media query that turns playback off. */
  var REDUCED_MOTION = '(prefers-reduced-motion: reduce)';

  /**
   * @typedef {{dry_below: number, dry: string, bands: Array<{high: ?number, key: string}>}} BandScale
   * @typedef {{run: string, times: string[], points: number[][],
   *     snow: number[][], rain?: string[]}} Hours
   * @typedef {{play: string, pause: string, hour: string,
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
   * An hour's label: its day and UTC time, the timeline's position (Hugo,
   * 20 Dec 2026). That the dots hold the 24 h to the hour is the key's to
   * say, not the label's.
   *
   * @param {Strings} strings The root's data-string-* labels.
   * @param {Object<string, string>} days Each day's label, by YYYY-MM-DD.
   * @param {string} hourIso The hour, ISO-8601 UTC.
   * @param {number} index The hour, from the run's 00:00.
   * @returns {string}
   */
  function rollingLabel(strings, days, hourIso, index) {
    var day = hourIso.slice(0, 10);
    return interpolate(strings.hour, { day: days[day] || day, hour: hourIso.slice(11, 16) });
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
      wholeDay: string('whole-day'),
      unavailable: string('unavailable'),
      past: string('past'),
    };
    /** @type {BandScale} */
    var scale = readJson(doc, 'storm-timeline-bands') || { dry_below: 1, dry: 'snow-dry', bands: [] };
    /** @type {Object<string, string>} */
    var days = readJson(doc, 'storm-timeline-days') || {};
    var dayKeys = Object.keys(days).sort();
    var mapRoot = doc.querySelector('[data-storm-map]');

    var mode = 'daily';
    var index = Number(scrubber.value) || 0;
    var last = Number(scrubber.max) || 0;
    var playing = false;
    var failed = false;
    // On a day off the axis, a past day (SNOW-1698); apart from `failed`.
    var offAxis = timeline.hasAttribute('data-timeline-past');
    // A run with no hours: Play steps whole days and nothing is fetched.
    var daysOnly = timeline.hasAttribute('data-timeline-days-only');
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
            return true;
          })
          .catch(function () {
            disable();
            return false;
          });
      }
      return /** @type {Promise<boolean>} */ (loading);
    }

    var fill = /** @type {?HTMLElement} */ (timeline.querySelector('[data-storm-timeline-fill]'));
    var dots = /** @type {HTMLElement[]} */ (
      Array.from(timeline.querySelectorAll('[data-storm-timeline-track] [data-day-link]'))
    );

    /**
     * Fill the line up to the knob and darken the dots it has reached. The
     * line is inset by the knob's radius, as the knob's centre is.
     */
    function paintTrack() {
      var share = last > 0 ? index / last : 0;
      if (fill) fill.style.setProperty('--fill', String(share));
      dots.forEach(function (dot) {
        var at = dayKeys.indexOf(dot.getAttribute('data-day-link') || '');
        dot.toggleAttribute('data-passed', at >= 0 && at * DAY_HOURS + DAY_MIDDLE <= index);
      });
    }
    paintTrack();

    /** Draw the current hour: the map, the label and, past midnight, the day. */
    function render() {
      scrubber.value = String(index);
      paintTrack();
      if (mode !== 'hourly' || !hours) return;
      var hourIso = hours.times[index];
      doc.dispatchEvent(new CustomEvent(HOUR_EVENT, { detail: { index: index, hour: hourIso } }));
      var core = /** @type {any} */ (self).pwaStormMapCore;
      var map = /** @type {any} */ (self).pwaStormMap;
      if (core && map) {
        core.showHour(map, hourFeatures(hours, index, scale));
      }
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
      if (daysOnly) {
        if (now - since >= DAY_MS) {
          since = now;
          var at = dayKeys.indexOf(shownDay) + 1;
          showWholeDay(at);
          if (at >= dayKeys.length - 1) {
            pause();
            return;
          }
        }
        frame = self.requestAnimationFrame(step);
        return;
      }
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

    /**
     * Show a day whole while playing day by day: the map, the label and
     * the cursor in the day's middle. Playback goes on.
     *
     * @param {number} at The day's place on the axis.
     */
    function showWholeDay(at) {
      var day = dayKeys[at];
      if (!day) return;
      shownDay = day;
      index = at * DAY_HOURS + DAY_MIDDLE;
      render();
      setLabel(interpolate(strings.wholeDay, { day: days[day] || day }));
      var stormDays = /** @type {any} */ (self).pwaStormDays;
      if (stormDays) stormDays.show(day, { replace: true });
    }

    /** @returns {Promise<void>} once playing, or refused */
    function start() {
      if (reduced() || failed || offAxis) return Promise.resolve();
      if (daysOnly) {
        if (playing) return Promise.resolve();
        if (dayKeys.indexOf(shownDay) >= dayKeys.length - 1) showWholeDay(0);
        playing = true;
        since = null;
        showPlaying(true);
        frame = self.requestAnimationFrame(step);
        return Promise.resolve();
      }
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
      if (offAxis || daysOnly) return Promise.resolve();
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
      if (!day || (day === shownDay && mode === 'daily' && !playing)) {
        index = Number(scrubber.value);
        paintTrack();
        return;
      }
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
        return {
          mode: mode,
          index: index,
          playing: playing,
          failed: failed,
          offAxis: offAxis,
          daysOnly: daysOnly,
        };
      },
    };
  }

  self.pwaStormTimeline = Object.freeze({
    HOUR_MS: HOUR_MS,
    DAY_MS: DAY_MS,
    SHOWN_EVENT: SHOWN_EVENT,
    HOUR_EVENT: HOUR_EVENT,
    interpolate: interpolate,
    bandFor: bandFor,
    hourFeatures: hourFeatures,
    tenthsLikePython: tenthsLikePython,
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
