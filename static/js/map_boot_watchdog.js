// @ts-check
/*
 * static/js/map_boot_watchdog.js — the map boot watchdog on /map/
 * (SNOW-1624).
 *
 * A map that never starts used to leave the reader on a blank map with no
 * way out but knowing to reload. This script watches for map.js's start
 * mark (`data-map-started` on <html>, set in `onFirstStyleLoad`) and, when
 * it does not come:
 *
 * - at 10 s shows the header's reload roundel (#map-reload-roundel), makes
 *   it pulse, and sends one `map.boot_stalled` beacon;
 * - at 20 s, if the roundel was not tapped and the map still has not
 *   started, reloads the page, once per tab and path (a sessionStorage
 *   mark), so a map that stalls again keeps the pulsing roundel and never
 *   reloads in a loop.
 *
 * A tap on the roundel reloads at once. A late start at any point cancels
 * the pending reload, clears the mark, stops the pulse and puts the roundel
 * back as the server rendered it: hidden, or on show without the pulse
 * while the map_reload_roundel switch is on (`data-reload-always`). A
 * start in time clears the mark too, so the next stall may reload again.
 *
 * NO ROUNDEL. On a page whose header has no #map-reload-roundel bound
 * (the header without the map's controls), the beacon and the one
 * automatic reload still happen: the reload is the recovery, and the
 * roundel only the affordance that offers it sooner. Nothing waits on the
 * roundel being found.
 *
 * BACK/FORWARD CACHE. A page restored from the bfcache (`pageshow` with
 * `persisted`) resumes its timers where they froze, so a stalled page left
 * with its reload due would reload the moment it came back. Instead the
 * watchdog starts over from the restore: the roundel goes back as
 * rendered, and the 10 s and 20 s deadlines count again from then. The
 * stall is not reported a second time for the same page load.
 *
 * LOAD ORDER: a classic script loaded WITHOUT defer in map.html's head,
 * after map_boot_watchdog_core.js, so its first deadline counts from the
 * moment the page begins to parse rather than from `load`: the stall this
 * guards against is often a script that never finished downloading. Only
 * the roundel binds at DOMContentLoaded, or at the stall deadline if a
 * deferred script that has not arrived still holds that event back. It
 * depends on nothing else — not telemetry.js, not db.js — because those are among what may
 * not have run; the beacon is its own.
 *
 * The rules are static/js/map_boot_watchdog_core.js's. Publishes
 * `self.pwaMapBootWatchdog` with reload(), the one way it reloads, so the
 * tests can stand in for a navigation jsdom cannot make.
 */
(function mapBootWatchdogInit() {
  'use strict';

  const core = self.pwaMapBootWatchdogCore;
  if (!core) return;

  const root = document.documentElement;
  let startedAt = Date.now();
  // The path only: a query can carry a share token.
  const path = window.location.pathname;

  const api = {
    /** Reload the page. */
    reload: () => {
      window.location.reload();
    },
  };
  self.pwaMapBootWatchdog = api;

  /** @type {?HTMLElement} */
  let roundel = null;
  let stalled = false;
  let tapped = false;
  let done = false;
  let reported = false;
  /** @type {?ReturnType<typeof setTimeout>} */
  let stallTimer = null;
  /** @type {?ReturnType<typeof setTimeout>} */
  let reloadTimer = null;
  /** @type {?MutationObserver} */
  let observer = null;

  /**
   * The tab's sessionStorage, or null where reaching it throws.
   *
   * @returns {?Storage} sessionStorage, or null.
   */
  const storage = () => {
    try {
      return window.sessionStorage;
    } catch (_e) {
      return null;
    }
  };

  /**
   * One meta tag's content, or null when the page has none.
   *
   * @param {string} name The meta's name.
   * @returns {?string} Its content.
   */
  const meta = (name) => {
    const el = document.querySelector('meta[name="' + name + '"]');
    return el ? el.getAttribute('content') : null;
  };

  /** @returns {boolean} Whether map.js has marked its start. */
  const started = () => root.hasAttribute(core.ATTRIBUTE);

  /** @returns {number} Milliseconds since the script ran. */
  const elapsed = () => Date.now() - startedAt;

  /**
   * Draw the roundel for the current state. Binds it first if it is not yet
   * bound: a deferred script still downloading holds DOMContentLoaded back,
   * so the stall deadline cannot wait for that event — the header is parsed
   * long before then, and the roundel must show while the bundle hangs.
   */
  const render = () => {
    if (!roundel) bind();
    if (!roundel) return;
    const state = core.roundelState({
      stalled: stalled,
      started: started(),
      always: roundel.hasAttribute('data-reload-always'),
    });
    roundel.hidden = state.hidden;
    roundel.classList.toggle(core.PULSE_CLASS, state.pulsing);
  };

  /**
   * Send the one stall beacon, when the master switch is on and the page
   * knows its build (the receiver refuses an envelope without one). Not
   * while the device says it is offline: the beacon could not arrive.
   */
  const report = () => {
    if (reported) return;
    reported = true;
    try {
      if (!core.telemetryEnabled(meta('pwa-telemetry-enabled'))) return;
      const clientVersion = (meta('pwa-app-version') || '').trim();
      if (!clientVersion) return;
      if (!navigator.sendBeacon || navigator.onLine === false) return;
      const envelope = core.buildEnvelope({
        path: path,
        elapsedMs: elapsed(),
        clientVersion: clientVersion,
        now: new Date(),
      });
      navigator.sendBeacon(
        '/api/telemetry',
        new Blob([JSON.stringify(envelope)], { type: 'application/json' }),
      );
    } catch (_e) {
      // Telemetry never breaks the page.
    }
  };

  /** The map started: stand everything down and clear the mark. */
  const onStarted = () => {
    if (done) return;
    done = true;
    if (stallTimer !== null) clearTimeout(stallTimer);
    if (reloadTimer !== null) clearTimeout(reloadTimer);
    if (observer) observer.disconnect();
    core.clearMark(storage(), path);
    render();
  };

  /** The second deadline: reload once, unless tapped, started or marked. */
  const onReloadDue = () => {
    reloadTimer = null;
    if (started()) {
      onStarted();
      return;
    }
    const wait = core.STALL_MS + core.RELOAD_MS - elapsed();
    if (wait > 0) {
      // A timer that fired a hair early: wait out the rest.
      reloadTimer = setTimeout(onReloadDue, wait);
      return;
    }
    const store = storage();
    const due = core.autoReloadDue({
      elapsedMs: elapsed(),
      started: false,
      tapped: tapped,
      marked: core.hasMark(store, path),
    });
    // Reload only when the mark was kept: a tab that cannot remember the
    // first reload must not make a second.
    if (due && core.setMark(store, path)) api.reload();
  };

  /** The first deadline: show and pulse the roundel, and report once. */
  const onStall = () => {
    stallTimer = null;
    if (started()) {
      onStarted();
      return;
    }
    if (!core.isStalled(elapsed(), false)) {
      // A timer that fired a hair early: wait out the rest.
      stallTimer = setTimeout(onStall, core.STALL_MS - elapsed());
      return;
    }
    stalled = true;
    render();
    report();
    reloadTimer = setTimeout(onReloadDue, core.RELOAD_MS);
  };

  /**
   * Find the roundel, wire its tap and draw it for the current state. Safe to
   * call more than once: it binds only the first time it finds the element.
   */
  function bind() {
    if (roundel) return;
    const el = document.getElementById('map-reload-roundel');
    if (!el) return;
    roundel = el;
    el.addEventListener('click', () => {
      tapped = true;
      if (reloadTimer !== null) clearTimeout(reloadTimer);
      api.reload();
    });
    render();
  }

  if (started()) {
    onStarted();
  } else {
    stallTimer = setTimeout(onStall, core.STALL_MS);
    if (typeof MutationObserver === 'function') {
      observer = new MutationObserver(() => {
        if (started()) onStarted();
      });
      observer.observe(root, { attributes: true, attributeFilter: [core.ATTRIBUTE] });
    }
  }

  /**
   * Start over on a restore from the back/forward cache: cancel the frozen
   * timers, put the roundel back as rendered and count both deadlines
   * again from now, unless the map had started before the page was left.
   *
   * @param {PageTransitionEvent} event The pageshow event.
   */
  const onPageShow = (event) => {
    if (!event.persisted || done) return;
    if (stallTimer !== null) clearTimeout(stallTimer);
    if (reloadTimer !== null) clearTimeout(reloadTimer);
    reloadTimer = null;
    stalled = false;
    tapped = false;
    startedAt = Date.now();
    render();
    if (started()) {
      onStarted();
      return;
    }
    stallTimer = setTimeout(onStall, core.STALL_MS);
  };
  window.addEventListener('pageshow', onPageShow);

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', bind, { once: true });
  } else {
    bind();
  }
})();
