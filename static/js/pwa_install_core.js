// @ts-check
/*
 * static/js/pwa_install_core.js — when Snowdesk may ask to be installed
 * (SNOW-1513), and when a download needs the installed app (SNOW-1589).
 *
 * The whole decision, pure: every input is passed in, so it is tested
 * without a browser (tests/js/test_pwa_install_core.js). The DOM layer,
 * static/js/pwa_install.js, reads the real environment and calls it.
 *
 * Install moments
 * ---------------
 * A prompt is asked for at a moment where installing helps the reader:
 *
 *   alerts    they switched on "Alerts for this region" on an iPhone in
 *             Safari, where alerts need the installed app;
 *   download  they tapped Download in a phone browser, where area
 *             downloads need the installed app (SNOW-1589);
 *   saved     they dropped a pin or created a trip;
 *   visit     their third visit within VISIT_WINDOW_MS;
 *   menu      they chose "Install the app" in the avatar or "?" menu.
 *
 * Every moment but ``menu`` and ``download`` needs ``eligible(env)``: signed in, a phone,
 * in the browser, online, not mid-task, not already asked this visit, and
 * at least the second visit (so a first visit is never interrupted).
 * ``visit`` also needs VISIT_THRESHOLD visits and no dismissal within
 * DISMISS_COOLOFF_MS. ``menu`` is the reader asking, so it needs only
 * signed in, a phone and the browser.
 *
 * Exports (frozen ``self.pwaInstallCore``):
 *   VISIT_WINDOW_MS, MIN_VISITS_FOR_MOMENT, VISIT_THRESHOLD,
 *   DISMISS_COOLOFF_MS, MOMENTS
 *   recordVisit(history, now, sessionCounted) → number[]
 *   inCoolOff(dismissedAt, now)               → boolean
 *   eligible(env)                             → boolean
 *   momentAllowed(moment, env)                → boolean
 *   downloadsNeedApp(env)                     → boolean
 */

(function () {
  'use strict';

  var DAY_MS = 24 * 60 * 60 * 1000;
  // Visits older than this no longer count towards the visit moment.
  var VISIT_WINDOW_MS = 14 * DAY_MS;
  // A moment is refused until this visit: the first one is never asked.
  var MIN_VISITS_FOR_MOMENT = 2;
  // The visit moment's own threshold: the third visit in the window.
  var VISIT_THRESHOLD = 3;
  // A dismissed visit banner stays away this long.
  var DISMISS_COOLOFF_MS = 30 * DAY_MS;

  var MOMENTS = Object.freeze(['alerts', 'download', 'saved', 'visit', 'menu']);

  /**
   * @typedef {Object} InstallEnv
   * @property {boolean} signedIn           the pwa-user-id meta is non-empty
   * @property {boolean} phone              under the 640px phone breakpoint
   * @property {boolean} standalone         already running as the installed app
   * @property {boolean} online             navigator.onLine and not offline mode
   * @property {boolean} midTask            drawing, placing, a form panel, the welcome card
   * @property {boolean} promptedThisVisit  a moment already showed this visit
   * @property {number}  visits             visits in the window, this one included
   * @property {number}  [dismissedAt]      ms timestamp of the last visit-banner dismissal
   * @property {number}  [now]              ms timestamp, for the cool-off
   */

  /**
   * The visit history after this page load: pruned to VISIT_WINDOW_MS, and
   * with ``now`` added unless this browsing session already counted.
   *
   * @param {unknown} history  the stored array of ms timestamps (anything else reads as none)
   * @param {number} now
   * @param {boolean} sessionCounted
   * @returns {number[]}
   */
  function recordVisit(history, now, sessionCounted) {
    var list = Array.isArray(history) ? history : [];
    /** @type {number[]} */
    var kept = [];
    for (var i = 0; i < list.length; i++) {
      var at = list[i];
      if (typeof at === 'number' && Number.isFinite(at) && at <= now && now - at < VISIT_WINDOW_MS) {
        kept.push(at);
      }
    }
    if (!sessionCounted) kept.push(now);
    return kept;
  }

  /**
   * True while a dismissal is under DISMISS_COOLOFF_MS old. A missing or
   * corrupt timestamp is no dismissal, so a bad value cannot block for good.
   *
   * @param {unknown} dismissedAt
   * @param {number} now
   * @returns {boolean}
   */
  function inCoolOff(dismissedAt, now) {
    if (typeof dismissedAt !== 'number' || !Number.isFinite(dismissedAt) || dismissedAt <= 0) {
      return false;
    }
    return now - dismissedAt < DISMISS_COOLOFF_MS;
  }

  /**
   * Whether the reader is somewhere they may be asked at all.
   *
   * @param {InstallEnv} env
   * @returns {boolean}
   */
  function eligible(env) {
    return (
      !!env.signedIn &&
      !!env.phone &&
      !env.standalone &&
      !!env.online &&
      !env.midTask &&
      !env.promptedThisVisit &&
      (env.visits || 0) >= MIN_VISITS_FOR_MOMENT
    );
  }

  /**
   * Whether ``moment`` may show now.
   *
   * @param {string} moment
   * @param {InstallEnv} env
   * @returns {boolean}
   */
  function momentAllowed(moment, env) {
    if (moment === 'menu') return !!env.signedIn && !!env.phone && !env.standalone;
    if (moment === 'download') return downloadsNeedApp(env);
    if (MOMENTS.indexOf(moment) === -1) return false;
    if (!eligible(env)) return false;
    if (moment === 'visit') {
      if ((env.visits || 0) < VISIT_THRESHOLD) return false;
      if (inCoolOff(env.dismissedAt, env.now || 0)) return false;
    }
    return true;
  }

  /**
   * Whether a new area download must wait for the installed app: a phone
   * browser. Desktop and the installed app download as they always have
   * (docs/decisions/downloads-live-in-the-app-on-phones.md).
   *
   * @param {{phone?: boolean, standalone?: boolean}} env
   * @returns {boolean}
   */
  function downloadsNeedApp(env) {
    return !!env.phone && !env.standalone;
  }

  self.pwaInstallCore = Object.freeze({
    VISIT_WINDOW_MS: VISIT_WINDOW_MS,
    MIN_VISITS_FOR_MOMENT: MIN_VISITS_FOR_MOMENT,
    VISIT_THRESHOLD: VISIT_THRESHOLD,
    DISMISS_COOLOFF_MS: DISMISS_COOLOFF_MS,
    MOMENTS: MOMENTS,
    recordVisit: recordVisit,
    inCoolOff: inCoolOff,
    eligible: eligible,
    momentAllowed: momentAllowed,
    downloadsNeedApp: downloadsNeedApp,
  });
})();
