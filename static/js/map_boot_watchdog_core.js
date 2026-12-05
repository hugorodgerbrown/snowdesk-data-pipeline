// @ts-check
/*
 * static/js/map_boot_watchdog_core.js — the pure half of the map boot
 * watchdog (SNOW-1624).
 *
 * The watchdog notices a /map/ that never starts. map.js marks <html> with
 * `data-map-started` once its first style has loaded and the boot runs
 * (`onFirstStyleLoad`). Ten seconds after the page began to parse with no
 * mark, the header's reload roundel (#map-reload-roundel,
 * public/partials/_map_header_controls.html) shows and pulses, and one
 * `map.boot_stalled` event is sent. Ten seconds after that, if nobody has
 * tapped it and the map still has not started, the page reloads itself,
 * once per tab and path: a sessionStorage mark stops a second automatic
 * reload, so a map that stalls again keeps the pulsing roundel instead.
 * A late start at any point puts everything back.
 *
 * This file holds the rules; static/js/map_boot_watchdog.js holds the
 * timers, the DOM and the beacon. It is its own module for the reason
 * every `*_core.js` is: jsdom can test the rules without a page, and a
 * storage that throws (private browsing, blocked site data) must never
 * cost the reader the map.
 *
 * Publishes `self.pwaMapBootWatchdogCore`.
 */
(function mapBootWatchdogCoreInit() {
  'use strict';

  // How long after the script runs the map may take to start.
  const STALL_MS = 10 * 1000;
  // How long the pulsing roundel waits for a tap before reloading.
  const RELOAD_MS = 10 * 1000;
  // map.js's mark on <html> once its boot has begun.
  const ATTRIBUTE = 'data-map-started';
  // The telemetry event, allowlisted in apps/analytics/schema.py.
  const EVENT = 'map.boot_stalled';
  // The sessionStorage key's prefix; the path follows it.
  const MARK_PREFIX = 'snowdesk.map.boot_reloaded:';
  // The class that pulses the roundel (static/css/map.css).
  const PULSE_CLASS = 'map-reload-roundel--pulse';

  /**
   * Whether the map has stalled: past the first deadline and not started.
   *
   * @param {number} elapsedMs Milliseconds since the script ran.
   * @param {boolean} started Whether map.js has marked its start.
   * @returns {boolean} True once STALL_MS has passed with no start.
   */
  function isStalled(elapsedMs, started) {
    return !started && elapsedMs >= STALL_MS;
  }

  /**
   * Whether the page should reload itself now.
   *
   * @param {{elapsedMs: number, started: boolean, tapped: boolean,
   *   marked: boolean}} state Milliseconds since the script ran; whether
   *   the map has started; whether the roundel was tapped; whether this
   *   tab already reloaded this path once.
   * @returns {boolean} True past both deadlines, untapped, unstarted and
   *   unmarked.
   */
  function autoReloadDue(state) {
    if (state.started || state.tapped || state.marked) return false;
    return state.elapsedMs >= STALL_MS + RELOAD_MS;
  }

  /**
   * How the roundel should look.
   *
   * @param {{stalled: boolean, started: boolean, always: boolean}} state
   *   Whether the stall deadline passed; whether the map has started;
   *   whether the map_reload_roundel switch keeps it on show.
   * @returns {{hidden: boolean, pulsing: boolean}} Hidden unless stalled
   *   or always on; pulsing only while stalled and not started.
   */
  function roundelState(state) {
    if (state.stalled && !state.started) return { hidden: false, pulsing: true };
    return { hidden: !state.always, pulsing: false };
  }

  /**
   * The sessionStorage key for one path's automatic reload.
   *
   * @param {string} path The page's path, never its query.
   * @returns {string} The key.
   */
  function markKey(path) {
    return MARK_PREFIX + path;
  }

  /**
   * Whether this tab already reloaded this path by itself.
   *
   * @param {?Storage} storage sessionStorage, or null.
   * @param {string} path The page's path.
   * @returns {boolean} True when the mark is set. False when storage is
   *   unreachable — which also stops the reload (see setMark).
   */
  function hasMark(storage, path) {
    if (!storage) return false;
    try {
      return storage.getItem(markKey(path)) === '1';
    } catch (_e) {
      return false;
    }
  }

  /**
   * Set the mark before an automatic reload.
   *
   * @param {?Storage} storage sessionStorage, or null.
   * @param {string} path The page's path.
   * @returns {boolean} Whether the mark was kept. The caller reloads only
   *   when it was, so a tab that cannot remember never reloads in a loop.
   */
  function setMark(storage, path) {
    if (!storage) return false;
    try {
      storage.setItem(markKey(path), '1');
      return true;
    } catch (_e) {
      return false;
    }
  }

  /**
   * Clear the mark, once the map has started.
   *
   * @param {?Storage} storage sessionStorage, or null.
   * @param {string} path The page's path.
   */
  function clearMark(storage, path) {
    if (!storage) return;
    try {
      storage.removeItem(markKey(path));
    } catch (_e) {
      // Nothing to clear that can be reached.
    }
  }

  /**
   * Whether the telemetry master switch is on, from its meta tag's content.
   *
   * Mirrors static/js/telemetry.js: only the literal "0" is off.
   *
   * @param {?string} content The `pwa-telemetry-enabled` meta's content,
   *   or null when the page has no tag.
   * @returns {boolean} Whether to send.
   */
  function telemetryEnabled(content) {
    return content !== '0';
  }

  /**
   * The envelope for one stall, in the shape apps/analytics/schema.py
   * validates. It names nobody: no session, no user, and of the page only
   * its path (never its query, which can carry a share token) and how
   * long it had waited.
   *
   * @param {{path: string, elapsedMs: number, clientVersion: string,
   *   now: Date}} input The page's path; milliseconds since the script
   *   ran; the page's build (the `pwa-app-version` meta); the time.
   * @returns {object} The envelope.
   */
  function buildEnvelope(input) {
    return {
      event: EVENT,
      timestamp: input.now.toISOString(),
      client_version: input.clientVersion,
      session_id: null,
      user_id: null,
      platform: null,
      install_state: null,
      sw_state: null,
      connection: null,
      properties: {
        path: input.path,
        elapsed_ms: Math.max(0, Math.round(input.elapsedMs)),
      },
    };
  }

  self.pwaMapBootWatchdogCore = Object.freeze({
    STALL_MS: STALL_MS,
    RELOAD_MS: RELOAD_MS,
    ATTRIBUTE: ATTRIBUTE,
    EVENT: EVENT,
    PULSE_CLASS: PULSE_CLASS,
    isStalled: isStalled,
    autoReloadDue: autoReloadDue,
    roundelState: roundelState,
    markKey: markKey,
    hasMark: hasMark,
    setMark: setMark,
    clearMark: clearMark,
    telemetryEnabled: telemetryEnabled,
    buildEnvelope: buildEnvelope,
  });
})();
