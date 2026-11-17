/*
 * static/js/pwa_install.js — Install-prompt orchestration (SNOW-379,
 * asked at install moments since SNOW-1513).
 *
 * Snowdesk asks a signed-in phone reader to install it at the moments
 * installing helps them, with a reason that fits the platform: alerts on
 * iPhone, where they need the installed app, and the app itself on
 * Android. Desktop is never asked. The decision is
 * static/js/pwa_install_core.js's (window.pwaInstallCore); this module
 * reads the page into its inputs and draws the answer.
 *
 * Install moments — window.pwaInstall.offer(moment, opts)
 * -------------------------------------------------------
 * Every caller asks through ``offer``, inline at its own moment:
 *
 *   alerts    the region bulletin's "Alerts for this region" switched on,
 *             on an iPhone in Safari (handled here, on its htmx swap):
 *             a nudge in ``[data-pwa-install-slot="alerts"]``.
 *   download  map_region_download.js / map_custom_download.js, when a run
 *             finishes: #pwa-install-download, naming the area.
 *   saved     favourites.js, on a new pin's confirmation, and a new trip's
 *             "Trip created." (trips/trip_list.html marks its slot
 *             ``data-pwa-install-auto``): a nudge in
 *             ``[data-pwa-install-slot="saved"]``.
 *   visit     here, at load: the third visit in 14 days. The iPhone guide
 *             (#pwa-install-ios) or, with a deferred beforeinstallprompt,
 *             the Android banner (#pwa-install-banner).
 *   menu      the avatar and "?" menus' "Install the app"
 *             (``data-pwa-install="menu"``): opens the guide or the
 *             browser's prompt. Ignores the cool-off and the once-per-visit
 *             key, so it works after a dismissal.
 *
 * A shown moment stamps the once-per-visit key and emits
 * ``pwa.install.prompted`` with ``{moment}``. Any ``[data-pwa-install]``
 * button (a nudge's, the settings page's "Show me how") opens the iPhone
 * guide, the deferred prompt, or — with neither — the guide's generic
 * browser-menu line.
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
 *               ``form[data-sheet-fit]``), or the "Explore Snowdesk"
 *               welcome card (#map-tour-offer) being open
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
 * failed after the dialog). On a map page it waits for <html
 * data-map-welcome-settled> from map_tour_offer.js.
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

  // The English for includes/_pwa_install_prompt.html's strings template,
  // used only when it is missing.
  // `var`, the shape tests/test_js_strings_are_translatable.py reads.
  var STRINGS_FALLBACKS = {
    'pitch-alerts': 'Snowdesk tells you when the bulletin changes for your places.',
    'pitch-app': 'The whole screen for the map, and Map, Today and Saved one tap apart.',
    'download-title': '%(area)s is ready offline',
    'download-title-unnamed': 'Your area is ready offline',
    'alerts-line': 'Alerts on iPhone need the app',
    'alerts-cta': 'Show me how',
    'saved-line': 'Get told when its bulletin changes.',
    'saved-cta': 'Install the app.',
  };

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

  /** @returns {Object<string, string>} the module's copy. */
  function strings() {
    return window.pwaStrings
      ? window.pwaStrings.read('pwa-install-strings-template', STRINGS_FALLBACKS)
      : STRINGS_FALLBACKS;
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
    if (isShown(document.getElementById('map-tour-offer'))) return true;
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
   * Reveal a hidden prompt and note which moment opened it, so a dismissal
   * can tell a visit banner (cool-off) from any other.
   * @param {HTMLElement | null} el
   * @param {string} moment
   * @returns {boolean} whether it is now showing.
   */
  function reveal(el, moment) {
    if (!el) return false;
    el.setAttribute('data-pwa-install-moment', moment);
    el.classList.remove('hidden');
    return true;
  }

  /**
   * Open the Add to Home Screen guide: the iPhone steps, or the generic
   * browser-menu line where neither the iPhone flow nor a deferred prompt
   * is available. Leads with the platform's pitch.
   * @param {string} moment
   * @returns {boolean}
   */
  function openGuide(moment) {
    const guide = document.getElementById('pwa-install-ios');
    if (!guide) return false;
    const platform = installPlatform();
    const kind = platform === 'ios' ? 'ios' : 'generic';
    guide.querySelectorAll('[data-pwa-install-guide-part]').forEach((part) => {
      part.hidden = part.getAttribute('data-pwa-install-guide-part') !== kind;
    });
    const pitch = guide.querySelector('[data-pwa-install-pitch]');
    const c = core();
    if (pitch && c) pitch.textContent = strings()['pitch-' + c.pitchFor(platform)];
    return reveal(guide, moment);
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
   * The install itself, from a button the reader pressed: the iPhone guide,
   * the deferred prompt, or the generic guide.
   * @param {string} moment
   */
  function openInstall(moment) {
    if (installPlatform() !== 'ios' && deferredPrompt) {
      runPrompt(moment);
      return;
    }
    openGuide(moment);
  }

  /**
   * Note a dismissal. Only the visit banner's starts the 30-day cool-off:
   * every other moment is the reader's own, or happens once.
   * @param {string} moment
   * @param {string} banner
   */
  function recordDismissal(moment, banner) {
    if (moment === 'visit') writeItem('localStorage', DISMISS_KEY, String(Date.now()));
    emitTelemetry('pwa.install.dismissed', { banner: banner, moment: moment });
  }

  /**
   * Clone the nudge into a slot with the moment's line and button.
   * @param {Element | null} anchor
   * @param {string} moment
   * @returns {boolean}
   */
  function renderNudge(anchor, moment) {
    const template = /** @type {HTMLTemplateElement | null} */ (
      document.getElementById('pwa-install-nudge-template')
    );
    if (!anchor || !template) return false;
    const S = strings();
    const fragment = template.content.cloneNode(true);
    const text = fragment.querySelector('[data-pwa-install-nudge-text]');
    const button = fragment.querySelector('[data-pwa-install]');
    if (text) text.textContent = S[moment + '-line'] || '';
    if (button) {
      button.textContent = S[moment + '-cta'] || '';
      button.setAttribute('data-pwa-install', moment);
      // Already counted as prompted, when it rendered.
      button.setAttribute('data-pwa-install-counted', '');
    }
    const nudge = fragment.querySelector('[data-pwa-install-nudge]');
    if (nudge && anchor.hasAttribute('data-pwa-install-centred')) {
      nudge.classList.add('justify-center', 'text-center');
    }
    anchor.replaceChildren(fragment);
    // Slots ship hidden, so an empty one takes no room.
    anchor.removeAttribute('hidden');
    return true;
  }

  /**
   * The download banner, titled with the area's name.
   * @param {string} area
   * @returns {boolean}
   */
  function showDownload(area) {
    const banner = document.getElementById('pwa-install-download');
    if (!banner) return false;
    const S = strings();
    const title = document.getElementById('pwa-install-download-title');
    if (title) {
      title.textContent = area
        ? window.pwaStrings
          ? window.pwaStrings.interpolate(S['download-title'], { area: area })
          : S['download-title'].replace('%(area)s', area)
        : S['download-title-unnamed'];
    }
    return reveal(banner, 'download');
  }

  /**
   * Ask for an install prompt at ``moment``. Shows it only when the core
   * allows the moment now.
   *
   * @param {string} moment  'alerts' | 'download' | 'saved' | 'visit' | 'menu'
   * @param {{anchor?: Element | string | null, area?: string}} [opts]
   * @returns {boolean} whether a prompt showed.
   */
  function offer(moment, opts) {
    const c = core();
    if (!c || !c.momentAllowed(moment, readEnv())) return false;
    const options = opts || {};
    const anchor =
      typeof options.anchor === 'string' ? document.querySelector(options.anchor) : options.anchor;
    let shown = false;
    if (moment === 'alerts' || moment === 'saved') {
      shown = renderNudge(anchor || null, moment);
    } else if (moment === 'download') {
      shown = showDownload(typeof options.area === 'string' ? options.area : '');
    } else if (moment === 'visit') {
      if (installPlatform() === 'ios') {
        shown = openGuide('visit');
      } else if (deferredPrompt) {
        shown = reveal(document.getElementById('pwa-install-banner'), 'visit');
      }
    } else if (moment === 'menu') {
      openInstall('menu');
      shown = true;
    }
    if (!shown) return false;
    if (moment !== 'menu') writeItem('sessionStorage', PROMPTED_KEY, '1');
    emitTelemetry('pwa.install.prompted', { moment: moment });
    return true;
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
    const slots = document.querySelectorAll(
      '[data-region-alerts-switch] [data-pwa-install-slot="alerts"]',
    );
    for (const slot of slots) {
      const input = slot
        .closest('[data-region-alerts-switch]')
        .querySelector('input[name="alerts"]');
      if (!input || !input.checked) continue;
      if (needsHomeScreen()) offer('alerts', { anchor: slot });
      return;
    }
  }

  /** Bind the prompts' own controls. */
  function bindControls() {
    document.getElementById('pwa-install-accept')?.addEventListener('click', () => {
      const banner = document.getElementById('pwa-install-banner');
      banner?.classList.add('hidden');
      if (!deferredPrompt) {
        recordDismissal('visit', 'pwa-install-banner');
        return;
      }
      runPrompt('visit');
    });
    document.getElementById('pwa-install-download-accept')?.addEventListener('click', () => {
      document.getElementById('pwa-install-download')?.classList.add('hidden');
      openInstall('download');
    });
    // Every "Show me how" / "Install the app": the nudges', the settings
    // row's, and the menus' (which go through offer('menu')).
    document.addEventListener('click', (event) => {
      const target = /** @type {Element} */ (event.target);
      const button = target && target.closest ? target.closest('[data-pwa-install]') : null;
      if (!button) return;
      const moment = button.getAttribute('data-pwa-install') || '';
      if (moment === 'menu') {
        offer('menu');
        return;
      }
      if (!button.hasAttribute('data-pwa-install-counted')) {
        emitTelemetry('pwa.install.prompted', { moment: moment });
      }
      openInstall(moment);
    });
    // SNOW-486: the "×" on the banners is [data-action="dismiss"] inside a
    // [data-overlay], so static/js/overlays.js owns the hide; this module
    // records the dismissal.
    document.addEventListener('overlay:dismissed', (event) => {
      const el = event.detail && event.detail.overlay;
      if (!el) return;
      if (el.id === 'pwa-first-launch') {
        markFirstLaunchDone();
        return;
      }
      if (!['pwa-install-banner', 'pwa-install-ios', 'pwa-install-download'].includes(el.id)) {
        return;
      }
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
    const welcome = document.getElementById('map-tour-offer');
    const root = document.documentElement;
    // Never with the welcome card: on a page that has one, wait until
    // map_tour_offer.js has settled this visit's offer (not offered,
    // skipped, or answered). It is revealed only after load, the ratings
    // and a settle delay, so its visibility now says nothing.
    const ready = () => !welcome || (root.hasAttribute('data-map-welcome-settled') && !isShown(welcome));
    if (ready()) {
      show();
      return;
    }
    const observer = new MutationObserver(() => {
      if (!ready()) return;
      observer.disconnect();
      show();
    });
    observer.observe(root, { attributes: true, attributeFilter: ['data-map-welcome-settled'] });
    observer.observe(welcome, { attributes: true, attributeFilter: ['hidden', 'class'] });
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
  window.pwaInstall = Object.freeze({ offer: offer });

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
    // A trip just created (trips/trip_list.html): its slot asks itself.
    const tripSlot = document.querySelector('[data-pwa-install-slot="saved"][data-pwa-install-auto]');
    if (tripSlot) offer('saved', { anchor: tripSlot });
    offer('visit');
    firstLaunch().catch(() => {});
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', ready);
  } else {
    ready();
  }
})();
