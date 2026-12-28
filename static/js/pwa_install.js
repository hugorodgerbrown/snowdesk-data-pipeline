/*
 * static/js/pwa_install.js — Install-prompt orchestration (SNOW-379,
 * asked at install moments since SNOW-1513).
 *
 * Snowdesk asks a phone reader to install it at the moments installing
 * helps them, with one card that says what the app adds. Desktop is never
 * asked. The decision is
 * static/js/pwa_install_core.js's (window.pwaInstallCore); this module
 * reads the page into its inputs and draws the answer.
 *
 * Install moments — window.pwaInstall.offer(moment)
 * --------------------------------------------------
 * Every caller asks through ``offer``, inline at its own moment, and every
 * moment opens the one card, #pwa-install-card
 * (includes/_pwa_install_card.html, SNOW-1589):
 *
 *   download  map_region_download.js / map_custom_download.js, when Download
 *             is tapped in a phone browser (``downloadsNeedApp()``): no
 *             download starts. Every tap, signed in or not.
 *   alerts    the region bulletin's "Alerts for this region" switched on,
 *             on an iPhone in Safari (handled here, on its htmx swap).
 *   saved     favourites.js, on a new pin's confirmation, and a new trip's
 *             "Trip created." (trips/trip_list.html marks the page
 *             ``data-pwa-install-auto="saved"``).
 *   visit     here, at load: the third visit in 14 days. On Android only
 *             once the browser has offered its install prompt.
 *   menu      the avatar and "?" menus' "Install the app"
 *             (``data-pwa-install="menu"``). Ignores the cool-off and the
 *             once-per-visit key, so it works after a dismissal.
 *
 * The card says why it is here (SNOW-1767): a download needs the app, and a
 * guest an account too; and a guest on an iPhone with saves on the device is
 * told to sign in first, because the app will not have them.
 *
 * The card shows one foot: the iPhone steps, the Install button (a deferred
 * ``beforeinstallprompt``), or the browser-menu line. A shown moment emits
 * ``pwa.install.prompted`` with ``{moment}``; ``visit``, ``alerts`` and
 * ``saved`` also stamp the once-per-visit key. Any other
 * ``[data-pwa-install]`` button (the settings page's "Show me how") opens
 * the card too.
 *
 * Inputs read from the page
 * -------------------------
 *   signed in   <meta name="pwa-user-id"> is non-empty
 *   phone       matchMedia('(max-width: 639.98px)'), the tab bar's gate
 *   standalone  display-mode standalone, or iOS navigator.standalone
 *   online      navigator.onLine, and the network indicator
 *               (``[data-network-indicator]``, pwa_offline.js) not
 *               ``offline`` — which it reads in forced offline mode too
 *   mid-task    route drawing (``<html data-route-drawing>``), placing a
 *               pin (``window.PlacePicker.isActive()``), an open form panel
 *               (a shown ``[data-overlay]`` sheet with no detents — the map
 *               hold bar, the route draw sheet — or a shown sheet holding a
 *               ``form[data-sheet-fit]``), or the first-launch intro
 *               (#map-intro, SNOW-1729), a phone_guide.js card
 *               (SNOW-1756) or the map tour, which is the phone's
 *               walkthrough of the menus (#map-help-overlay, SNOW-1771),
 *               being open
 *
 * State
 * -----
 *   localStorage   pwa.install.visits        JSON ms timestamps, 14 days
 *                  pwa.install.dismissed_at  last visit-banner dismissal
 *                  pwa.install.installed_at  confirmed install
 *   sessionStorage pwa.install.visit_counted        this session counted
 *                  pwa.install.prompted_this_visit  a moment showed
 *   pwaDb meta:app pwa.install.first_launch_done     the first-launch card
 *                                                    is answered
 *
 * First launch (includes/_pwa_first_launch.html)
 * ----------------------------------------------
 * The installed app's first launch for a signed-in reader with alerts on
 * shows "Turn on alerts?" while Notification.permission is ``default``,
 * or ``granted`` with no ``push.subscribed_before`` (a registration that
 * failed after the dialog). It waits while the first-launch intro
 * (#map-intro, map_intro.js, SNOW-1729), a phone_guide.js card or the
 * walkthrough that follows the intro on a phone (#map-help-overlay,
 * SNOW-1771) is open.
 * "Turn on" is window.pwaAlertsOptin.enable() (alerts_optin.js).
 * ``first_launch_done`` is written on Skip, on success and on ``denied``;
 * an unanswered dialog or a failed registration leaves it unwritten.
 *
 * Persistent storage
 * ------------------
 * Once installed AND (on iOS) notification permission is granted,
 * ``navigator.storage.persist()`` is called to request that the OS keep
 * our IndexedDB / Cache Storage across storage-pressure evictions.
 *
 * Telemetry (SNOW-384), each stamped with ``platform``:
 *   pwa.install.prompted                — a moment showed ({moment})
 *   pwa.install.accepted                — user accepted the native prompt
 *   pwa.install.dismissed               — user dismissed a prompt
 *   pwa.install.completed               — ``appinstalled`` / standalone launch
 *   pwa.install.notifications_granted   — iOS install with permission granted
 */

(function () {
  'use strict';

  const VISITS_KEY = 'pwa.install.visits';
  const DISMISS_KEY = 'pwa.install.dismissed_at';
  const INSTALLED_KEY = 'pwa.install.installed_at';
  const VISIT_COUNTED_KEY = 'pwa.install.visit_counted';
  const PROMPTED_KEY = 'pwa.install.prompted_this_visit';
  const FIRST_LAUNCH_KEY = 'pwa.install.first_launch_done';
  // Written by alerts_optin.js once this device's push registration succeeds.
  const SUBSCRIBED_BEFORE_KEY = 'push.subscribed_before';
  // The SNOW-379 threshold's keys, cleared once: nothing reads them now.
  const RETIRED_KEYS = ['pwa.install.regions_viewed', 'pwa.install.time_engaged_ms'];

  const PHONE_QUERY = '(max-width: 639.98px)';

  // The ``beforeinstallprompt`` event, deferred until a moment uses it.
  let deferredPrompt = null;

  /** @returns {any} the pure core, or null before it has loaded. */
  function core() {
    return window.pwaInstallCore || null;
  }

  /**
   * A Storage call that never throws — Safari private mode does.
   * @param {'localStorage' | 'sessionStorage'} area
   * @param {string} k
   * @returns {string | null}
   */
  function readItem(area, k) {
    try {
      return window[area].getItem(k);
    } catch (_err) {
      return null;
    }
  }

  /**
   * @param {'localStorage' | 'sessionStorage'} area
   * @param {string} k
   * @param {string} v
   */
  function writeItem(area, k, v) {
    try {
      window[area].setItem(k, v);
    } catch (_err) {
      // Ignore.
    }
  }

  /**
   * @param {string} query
   * @returns {boolean}
   */
  function mediaMatches(query) {
    try {
      return !!(window.matchMedia && window.matchMedia(query).matches);
    } catch (_err) {
      return false;
    }
  }

  /**
   * True when the app is running as a home-screen installed shell,
   * either standard PWA display-mode or iOS Safari's legacy attribute.
   * @returns {boolean}
   */
  function isStandalone() {
    return mediaMatches('(display-mode: standalone)') || navigator.standalone === true;
  }

  /**
   * Feature-detect iOS Safari. ``'standalone' in navigator`` is
   * exclusive to iOS Safari; combined with a UA regex we avoid false
   * positives from desktop Safari devtools emulation.
   * @returns {boolean}
   */
  function isIOS() {
    try {
      return (
        'standalone' in navigator &&
        /iP(hone|ad|od)/.test(navigator.userAgent) &&
        !('MSStream' in window)
      );
    } catch (_err) {
      return false;
    }
  }

  /**
   * Coarse platform bucket: ``'ios'`` | ``'android'`` | ``'desktop'``.
   * Picks the pitch and stamps every telemetry event.
   * @returns {'ios' | 'android' | 'desktop'}
   */
  function installPlatform() {
    try {
      if (isIOS()) return 'ios';
      if (/Android/.test(navigator.userAgent)) return 'android';
    } catch (_err) {
      // Fall through to desktop.
    }
    return 'desktop';
  }

  /**
   * Best-effort telemetry emit — never breaks the install flow.
   * @param {string} event
   * @param {object} [properties]
   */
  function emitTelemetry(event, properties) {
    try {
      window.pwaTelemetry?.emit(event, { platform: installPlatform(), ...properties });
    } catch (_err) {
      // Ignore.
    }
  }

  /** @returns {boolean} the page was rendered for a signed-in reader. */
  function isSignedIn() {
    const meta = document.querySelector('meta[name="pwa-user-id"]');
    return !!(meta && (meta.getAttribute('content') || '').trim());
  }

  /** @returns {boolean} the device is online and not in offline mode. */
  function isOnline() {
    if (navigator.onLine === false) return false;
    const indicator = document.querySelector('[data-network-indicator]');
    return !(indicator && indicator.getAttribute('data-network-state') === 'offline');
  }

  /**
   * @param {Element | null} el
   * @returns {boolean} shown by both hide idioms (attribute and class).
   */
  function isShown(el) {
    return !!el && !el.hasAttribute('hidden') && !el.classList.contains('hidden');
  }

  /** @returns {boolean} the reader is in the middle of something. */
  function isMidTask() {
    if (document.documentElement.hasAttribute('data-route-drawing')) return true;
    try {
      if (window.PlacePicker && window.PlacePicker.isActive()) return true;
    } catch (_err) {
      // Not a task we can see.
    }
    if (isShown(document.getElementById('map-intro'))) return true;
    if (isShown(document.getElementById('phone-guide-sheet'))) return true;
    if (isShown(document.getElementById('map-help-overlay'))) return true;
    // The walkthrough is owed and opens once map_help.js has run
    // (phone_guide.js, SNOW-1771).
    if (document.documentElement.hasAttribute('data-map-tour-pending')) return true;
    // A form panel: an overlay sheet with no detents (a task, not an object
    // sheet), or any sheet holding a form that fits its content. Floating
    // banners and toasts hide by class (data-overlay-hide) and are not
    // panels. A finished download's framing bar is no longer a task.
    const sheets = document.querySelectorAll('[data-overlay]:not([data-overlay-hide])');
    for (const sheet of sheets) {
      if (!isShown(sheet)) continue;
      if (sheet.getAttribute('data-run-state') === 'done') continue;
      if (!sheet.hasAttribute('data-detents')) return true;
      if (sheet.querySelector('form[data-sheet-fit]')) return true;
    }
    return false;
  }

  /** @returns {number[]} the stored visit history. */
  function loadVisits() {
    try {
      const parsed = JSON.parse(readItem('localStorage', VISITS_KEY) || '[]');
      return Array.isArray(parsed) ? parsed : [];
    } catch (_err) {
      return [];
    }
  }

  /** Count this browsing session as a visit, once. */
  function recordVisit() {
    const c = core();
    if (!c || !isSignedIn() || isStandalone()) return;
    const counted = readItem('sessionStorage', VISIT_COUNTED_KEY) === '1';
    const history = c.recordVisit(loadVisits(), Date.now(), counted);
    writeItem('localStorage', VISITS_KEY, JSON.stringify(history));
    writeItem('sessionStorage', VISIT_COUNTED_KEY, '1');
  }

  /** @returns {Object} the environment the core decides on. */
  function readEnv() {
    const now = Date.now();
    const dismissedAt = Number(readItem('localStorage', DISMISS_KEY));
    const c = core();
    const visits = c ? c.recordVisit(loadVisits(), now, true).length : 0;
    return {
      signedIn: isSignedIn(),
      phone: mediaMatches(PHONE_QUERY),
      standalone: isStandalone(),
      online: isOnline(),
      midTask: isMidTask(),
      promptedThisVisit: readItem('sessionStorage', PROMPTED_KEY) === '1',
      visits: visits,
      dismissedAt: dismissedAt,
      now: now,
    };
  }

  /**
   * Show the install card with the one foot that fits this browser, and
   * note which moment opened it, so a dismissal can tell a visit card
   * (cool-off) from any other.
   * @param {string} moment
   * @returns {boolean} whether it is now showing.
   */
  function showCard(moment) {
    const card = document.getElementById('pwa-install-card');
    if (!card) return false;
    const foot = installPlatform() === 'ios' ? 'ios' : deferredPrompt ? 'prompt' : 'generic';
    card.querySelectorAll('[data-pwa-install-foot]').forEach((part) => {
      part.hidden = part.getAttribute('data-pwa-install-foot') !== foot;
    });
    card.setAttribute('data-pwa-install-moment', moment);
    showReasons(card, moment);
    card.classList.remove('hidden');
    return true;
  }

  /**
   * Say why the card is here (SNOW-1767): what a tapped Download needs, and,
   * to a guest on an iPhone who has saved something, that it stays behind.
   * A Home Screen app does not share Safari's storage, so signing in here
   * first is what takes the saves along; Android's app shares its browser's.
   * @param {Element} card
   * @param {string} moment
   */
  function showReasons(card, moment) {
    const guest = !isSignedIn();
    const download = moment === 'download' ? (guest ? 'download-guest' : 'download') : '';
    card.querySelectorAll('[data-pwa-install-why]').forEach((part) => {
      part.hidden = part.getAttribute('data-pwa-install-why') !== download;
    });
    if (!guest || installPlatform() !== 'ios') return;
    hasDeviceSaves().then((has) => {
      const saves = card.querySelector('[data-pwa-install-why="saves"]');
      if (!has || !saves) return;
      const link = document.getElementById('pwa-install-signin');
      if (link) window.snowdeskSigninCta?.bindNext(link, saves.getAttribute('data-signin-url'));
      saves.hidden = false;
    });
  }

  /** @returns {Promise<boolean>} whether a guest's places or routes are on this device. */
  async function hasDeviceSaves() {
    for (const store of [window.pwaSavedPlaces, window.pwaSavedRoutes]) {
      try {
        if (store && (await store.list()).length) return true;
      } catch (_err) {
        // Unreadable storage holds nothing we can name.
      }
    }
    return false;
  }

  /**
   * Run the browser's deferred install prompt.
   * @param {string} moment
   * @returns {Promise<void>}
   */
  async function runPrompt(moment) {
    const evt = deferredPrompt;
    deferredPrompt = null;
    try {
      evt.prompt();
      const choice = await evt.userChoice;
      if (choice && choice.outcome === 'accepted') {
        emitTelemetry('pwa.install.accepted', { moment: moment });
      } else {
        recordDismissal(moment, 'pwa-install-prompt');
      }
    } catch (_err) {
      recordDismissal(moment, 'pwa-install-prompt');
    }
  }

  /**
   * Note a dismissal. Only the visit card's starts the 30-day cool-off:
   * every other moment is the reader's own, or happens once.
   * @param {string} moment
   * @param {string} banner
   */
  function recordDismissal(moment, banner) {
    if (moment === 'visit') writeItem('localStorage', DISMISS_KEY, String(Date.now()));
    emitTelemetry('pwa.install.dismissed', { banner: banner, moment: moment });
  }

  /**
   * Ask for the install card at ``moment``. Shows it only when the core
   * allows the moment now.
   *
   * @param {string} moment  'alerts' | 'download' | 'saved' | 'visit' | 'menu'
   * @returns {boolean} whether the card showed.
   */
  function offer(moment) {
    const c = core();
    if (!c || !c.momentAllowed(moment, readEnv())) return false;
    // Android is asked at a visit only once it can install in one tap.
    if (moment === 'visit' && installPlatform() !== 'ios' && !deferredPrompt) return false;
    if (!showCard(moment)) return false;
    if (moment !== 'menu' && moment !== 'download') {
      writeItem('sessionStorage', PROMPTED_KEY, '1');
    }
    emitTelemetry('pwa.install.prompted', { moment: moment });
    return true;
  }

  /**
   * Whether a new area download must wait for the installed app: this is a
   * phone browser (pwaInstallCore.downloadsNeedApp). False before the core
   * loads, so a download is never blocked by a missing script.
   * @returns {boolean}
   */
  function downloadsNeedApp() {
    const c = core();
    return !!c && c.downloadsNeedApp(readEnv());
  }

  /**
   * True on an iPhone in Safari, where alerts need the app — the alerts
   * opt-in core's own verdict when it is loaded.
   * @returns {boolean}
   */
  function needsHomeScreen() {
    const optin = window.pwaAlertsOptinCore;
    const ua = navigator.userAgent || '';
    const isAppleMobile =
      /iPhone|iPad|iPod/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1);
    if (!optin) return isAppleMobile && !isStandalone();
    return (
      optin.pushSupport({
        hasServiceWorker: 'serviceWorker' in navigator,
        hasPushManager: 'PushManager' in window,
        hasNotification: typeof Notification !== 'undefined',
        permission: typeof Notification !== 'undefined' ? Notification.permission : '',
        isAppleMobile: isAppleMobile,
        isStandalone: isStandalone(),
      }) === 'needs-home-screen'
    );
  }

  /**
   * The alerts moment: "Alerts for this region" was just switched on (its
   * POST swapped the switch back in, checked).
   * @param {CustomEvent} event
   */
  function onAlertsSwap(event) {
    const detail = event.detail || {};
    const verb = detail.requestConfig && detail.requestConfig.verb;
    if (!verb || String(verb).toLowerCase() !== 'post') return;
    const fromSwitch = [detail.elt, detail.target].some(
      (node) => node && node.closest && node.closest('[data-region-alerts-switch]'),
    );
    if (!fromSwitch) return;
    const input = document.querySelector('[data-region-alerts-switch] input[name="alerts"]');
    if (input && input.checked && needsHomeScreen()) offer('alerts');
  }

  /** Bind the prompts' own controls. */
  function bindControls() {
    const card = () => document.getElementById('pwa-install-card');
    document.getElementById('pwa-install-accept')?.addEventListener('click', () => {
      const el = card();
      el?.classList.add('hidden');
      const moment = (el && el.getAttribute('data-pwa-install-moment')) || '';
      if (deferredPrompt) runPrompt(moment);
    });
    // Every "Install the app" and "Show me how": the menus' go through
    // offer('menu'); the settings row's opens the card as it is.
    document.addEventListener('click', (event) => {
      const target = /** @type {Element} */ (event.target);
      const button = target && target.closest ? target.closest('[data-pwa-install]') : null;
      if (!button) return;
      const moment = button.getAttribute('data-pwa-install') || '';
      if (moment === 'menu') {
        offer('menu');
        return;
      }
      if (showCard(moment)) emitTelemetry('pwa.install.prompted', { moment: moment });
    });
    // SNOW-486: the card's "×" is [data-action="dismiss"] inside a
    // [data-overlay], so static/js/overlays.js owns the hide; this module
    // records the dismissal.
    document.addEventListener('overlay:dismissed', (event) => {
      const el = event.detail && event.detail.overlay;
      if (!el) return;
      if (el.id === 'pwa-first-launch') {
        markFirstLaunchDone();
        return;
      }
      if (el.id !== 'pwa-install-card') return;
      recordDismissal(el.getAttribute('data-pwa-install-moment') || '', el.id);
    });
    document.addEventListener('htmx:afterSwap', onAlertsSwap);
  }

  /** Remember the first-launch card is answered, for good. */
  function markFirstLaunchDone() {
    try {
      window.pwaDb?.put('meta:app', { key: FIRST_LAUNCH_KEY, value: true })?.catch(() => {});
    } catch (_err) {
      // Ignore.
    }
  }

  /**
   * "Turn on": the alerts opt-in's whole subscribe. Written as answered on
   * success and on a refusal; an unanswered dialog or a failed
   * registration asks again next launch.
   * @param {HTMLElement} card
   * @returns {Promise<void>}
   */
  async function turnOnAlerts(card) {
    card.classList.add('hidden');
    try {
      const ok = await window.pwaAlertsOptin.enable();
      if (ok || Notification.permission === 'denied') markFirstLaunchDone();
    } catch (_err) {
      // Registration failed: ask again next launch.
    }
  }

  /**
   * The installed app's first launch: offer alerts, once answered.
   * @returns {Promise<void>}
   */
  async function firstLaunch() {
    const card = document.getElementById('pwa-first-launch');
    if (!card || !isStandalone()) return;
    if (typeof Notification === 'undefined' || Notification.permission === 'denied') return;
    if (!window.pwaDb) return;
    let row = null;
    let registered = null;
    try {
      row = await window.pwaDb.get('meta:app', FIRST_LAUNCH_KEY);
      registered = await window.pwaDb.get('meta:app', SUBSCRIBED_BEFORE_KEY);
    } catch (_err) {
      return;
    }
    if (row && row.value) return;
    // Permission granted but the device never registered (a registration
    // that failed after the dialog): ask again, so "Turn on" can finish.
    // Granted and registered is answered: alerts are on.
    if (Notification.permission === 'granted' && registered && registered.value) {
      markFirstLaunchDone();
      return;
    }
    document.getElementById('pwa-first-launch-accept')?.addEventListener('click', () => {
      turnOnAlerts(card);
    });
    const show = () => card.classList.remove('hidden');
    // Never over the first-launch intro (map_intro.js, which has opened it
    // by now if it opens by itself), nor over the phone guide's card
    // (phone_guide.js, SNOW-1756) or the walkthrough that follows the intro
    // on a phone (map_help.js, SNOW-1771): wait for them to close.
    const firsts = [
      document.getElementById('map-intro'),
      document.getElementById('phone-guide-sheet'),
      document.getElementById('map-help-overlay'),
    ];
    const root = document.documentElement;
    const ready = () => !firsts.some(isShown) && !root.hasAttribute('data-map-tour-pending');
    if (ready()) {
      show();
      return;
    }
    // Asked again a task later, not in the observer's microtask: the intro
    // hides first and phone_guide.js opens the walkthrough from a timer
    // queued as it closed, so the microtask saw neither up (SNOW-1771).
    let pending = false;
    const observer = new MutationObserver(() => {
      if (pending || !ready()) return;
      pending = true;
      window.setTimeout(() => {
        pending = false;
        if (!ready()) return;
        observer.disconnect();
        show();
      }, 0);
    });
    firsts.forEach((el) => {
      if (el) observer.observe(el, { attributes: true, attributeFilter: ['hidden', 'class'] });
    });
    observer.observe(root, { attributes: true, attributeFilter: ['data-map-tour-pending'] });
  }

  /**
   * Ask the browser to make our storage persistent. Called once we can
   * plausibly know the user is committed (installed + notification-
   * permission-granted on iOS).
   */
  async function requestPersistentStorage() {
    try {
      if (!('storage' in navigator) || typeof navigator.storage.persist !== 'function') {
        return;
      }
      const persisted = await navigator.storage.persist();
      try {
        console.info('pwa.storage.persisted', { result: persisted });
      } catch (_err) {
        // Ignore.
      }
    } catch (_err) {
      // Ignore.
    }
  }

  /**
   * Called after install detection. Records timestamp, requests
   * persistent storage.
   */
  async function onInstalled() {
    writeItem('localStorage', INSTALLED_KEY, String(Date.now()));
    emitTelemetry('pwa.install.completed');
    // On iOS, storage.persist() only reliably returns true once
    // notification permission has been granted. Elsewhere the browser
    // may auto-grant based on install state.
    if (isIOS()) {
      try {
        if ('Notification' in window && Notification.permission === 'granted') {
          emitTelemetry('pwa.install.notifications_granted');
          await requestPersistentStorage();
        }
      } catch (_err) {
        // Ignore.
      }
    } else {
      await requestPersistentStorage();
    }
  }

  // Capture the browser's install prompt so we can defer it. At desktop
  // and tablet widths nothing is revealed, but preventDefault() still
  // keeps Chromium's own mini-infobar off.
  window.addEventListener('beforeinstallprompt', (evt) => {
    evt.preventDefault();
    deferredPrompt = evt;
    offer('visit');
  });

  window.addEventListener('appinstalled', () => {
    onInstalled().catch(() => {});
  });

  // Declared in static/js/globals.d.ts.
  window.pwaInstall = Object.freeze({ offer: offer, downloadsNeedApp: downloadsNeedApp });

  function ready() {
    // Standalone launch — user already installed; fire the post-install
    // one-time work if we haven't recorded it yet.
    if (isStandalone() && !readItem('localStorage', INSTALLED_KEY)) {
      onInstalled().catch(() => {});
    }
    try {
      RETIRED_KEYS.forEach((k) => localStorage.removeItem(k));
    } catch (_err) {
      // Ignore.
    }
    recordVisit();
    bindControls();
    // A trip just created (trips/trip_list.html) asks for its moment.
    const auto = document.querySelector('[data-pwa-install-auto]');
    if (auto) offer(auto.getAttribute('data-pwa-install-auto') || 'saved');
    offer('visit');
    firstLaunch().catch(() => {});
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', ready);
  } else {
    ready();
  }
})();
