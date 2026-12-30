// @ts-check
/*
 * static/js/phone_guide.js — how to use the map with the five subject
 * panels, in a phone's bar (SNOW-1756, SNOW-1771) or the sidebar on a wider
 * screen (SNOW-1775).
 *
 *   - THE WALKTHROUGH OF THE MENUS is static/js/map_help.js's tour, on its
 *     phone step list. This module decides when it opens by itself and asks
 *     for it through window.pwaMapHelp.open(trigger), which says whether it
 *     opened. It replaced the "One map, five panels" and "The bar has
 *     changed" cards (SNOW-1771).
 *   - ONCE BY ITSELF. phone_guide_core.js decides: after the first-launch
 *     intro's Get started or Escape, on the next load where that one was a
 *     Show me or a link, and never over something open. map_help.js loads in
 *     the map bundle, after this one, so the hand-off waits for
 *     DOMContentLoaded, when every deferred script has run; it still comes
 *     before base.html's install prompts, which wait while the tour is up.
 *     KEY is written "shown" only once the tour has opened.
 *   - AFTER "WHERE TO START" (the intro opened by the "?" menu,
 *     `trigger: 'replay'` on 'snowdesk:map-intro-closed'), Get started or
 *     Escape is followed by the walkthrough every time. Never after a Show
 *     me, which hands over to a guide or a panel.
 *   - ONE CARD, `controls`, a <template> in public/partials/_phone_guide.html:
 *     the controls no panel covers, from the "?" (map_help_menu.js), which
 *     records nothing. A MapSheet card, so it is in the overlay registry and
 *     closes as every sheet does. BACK closes it, through a CloseWatcher, as
 *     it does a panel.
 *
 * Runs after phone_tabs.js, so after map_intro.js has opened the intro.
 */
(function phoneGuideInit() {
  'use strict';

  const core = self.pwaPhoneGuideCore;
  const gate = self.pwaPhoneTabsCore;
  const found = document.getElementById('phone-guide-sheet');
  if (!core || !gate || !found || !window.MapSheet) return;
  const sheet = found;
  const phoneTabs = gate;
  const guide = core;
  const intro = document.getElementById('map-intro');

  /** @typedef {'controls'} PhoneGuideCard */

  // Anything here on screen is a tour or a guide under way.
  // On <html> while the walkthrough is owed but map_help.js has not run.
  const PENDING = 'data-map-tour-pending';

  const GUIDES = [
    'map-help-overlay', 'map-help-mode', 'map-example-guide', 'map-example-pill',
    'map-example-finish', 'map-resort-guide-bar', 'map-resort-guide-pill',
    'map-resort-guide-finish',
  ];

  const controller = window.MapSheet.attach(sheet, {});

  /** @returns {string|null} The device's record; storage that throws is "shown". */
  function readState() {
    try {
      return localStorage.getItem(guide.KEY);
    } catch {
      return guide.SHOWN;
    }
  }

  /** @param {string} value */
  function writeState(value) {
    try {
      localStorage.setItem(guide.KEY, value);
    } catch {
      // Nowhere to keep it, and readState() says "shown" there.
    }
  }

  /** @returns {boolean} */
  function introSeen() {
    try {
      return localStorage.getItem(self.pwaMapIntroCore.SEEN_KEY) !== null;
    } catch {
      return true;
    }
  }

  /** @returns {boolean} Whether anything is over the map already. */
  function busy() {
    const root = document.documentElement;
    if (root.hasAttribute('data-map-sheet') || root.hasAttribute('data-route-drawing')) return true;
    if (document.getElementById('map')?.hasAttribute('data-route-rail-open')) return true;
    if (window.pwaMapOverlays?.openNames().length) return true;
    return GUIDES.some(function (id) {
      const el = document.getElementById(id);
      return !!el && !el.hidden;
    });
  }

  /** What the core decides from. */
  function reading() {
    return {
      inGate: phoneTabs.inGate(),
      installed: phoneTabs.installed(),
      state: readState(),
      introSeen: introSeen(),
      introOpen: !!intro && !intro.hidden,
    };
  }

  /**
   * Send one event, once telemetry.js is on the page: a card can open before.
   *
   * @param {string} name
   * @param {object} props
   */
  function emit(name, props) {
    if (window.pwaTelemetry || document.readyState === 'complete') {
      window.pwaTelemetry?.emit(name, props);
      return;
    }
    document.addEventListener('DOMContentLoaded', () => window.pwaTelemetry?.emit(name, props), { once: true });
  }

  /** @type {any} */
  let watcher = null;

  /** Let the phone's Back button close the card while it is up. */
  function watchBack() {
    const open = controller.isOpen();
    if (!open) {
      watcher?.destroy();
      watcher = null;
      return;
    }
    const CloseWatcher = /** @type {any} */ (window).CloseWatcher;
    if (watcher || typeof CloseWatcher !== 'function') return;
    const made = new CloseWatcher();
    made.addEventListener('close', function () {
      if (watcher !== made) return;
      watcher = null;
      controller.close();
    });
    watcher = made;
  }
  if (typeof MutationObserver === 'function') {
    new MutationObserver(watchBack).observe(sheet, { attributes: true, attributeFilter: ['hidden'] });
  }

  /**
   * Open a card. Nothing outside the gate: the words are for a map with the five panels.
   *
   * @param {PhoneGuideCard} card
   * @param {'auto'|'menu'} [trigger]
   * @returns {boolean} Whether it opened.
   */
  function open(card, trigger) {
    const template = document.getElementById('phone-guide-' + card + '-template');
    if (!(template instanceof HTMLTemplateElement) || !phoneTabs.inGate()) return false;
    if (controller.isOpen()) controller.close();
    sheet.replaceChildren(template.content.cloneNode(true));
    controller.open();
    /** @type {HTMLElement|null} */ (sheet.querySelector('[role="heading"]'))?.focus({ preventScroll: true });
    emit('map.phone_guide.shown', { card: card, trigger: trigger || 'menu' });
    return true;
  }

  /**
   * Run `fn` once map_help.js is on the page. A deferred script runs with
   * readyState already 'interactive', before the map bundle's map_help.js,
   * so that is not "ready": only window.pwaMapHelp or a finished load is.
   * Otherwise wait for DOMContentLoaded, which follows every deferred
   * script (as phone_tabs.js's openHelp does).
   *
   * @param {() => void} fn
   */
  function whenPageReady(fn) {
    if (window.pwaMapHelp || document.readyState === 'complete') {
      fn();
    } else {
      document.addEventListener('DOMContentLoaded', fn, { once: true });
    }
  }

  /**
   * Ask map_help.js for the walkthrough. Nothing outside the gate.
   *
   * @param {'auto'|'replay'} trigger
   * @returns {boolean} Whether it opened.
   */
  function openTour(trigger) {
    if (!phoneTabs.inGate()) return false;
    return !!window.pwaMapHelp?.open(trigger);
  }

  /**
   * Open the walkthrough if this device is owed it and nothing is up, once
   * the page is ready; record it only once it has opened.
   */
  function openOwed() {
    const root = document.documentElement;
    const owed = function () {
      const arrival = self.pwaMapIntroCore.ARRIVAL;
      return guide.cardFor(Object.assign(reading(), {
        linked: self.pwaMapIntroCore.isDeepLink(arrival.search, arrival.hash),
        busy: busy(),
      })) === 'tour';
    };
    // pwa_install.js runs between this script and map_help.js, and asks for
    // its cards then: PENDING holds them until the walkthrough has opened
    // or been passed over (SNOW-1771).
    if (owed()) root.setAttribute(PENDING, '');
    whenPageReady(function () {
      try {
        if (owed() && openTour('auto')) writeState(guide.SHOWN);
      } finally {
        root.removeAttribute(PENDING);
      }
    });
  }

  // × leaves the keyboard on a button that has just gone.
  document.addEventListener('overlay:dismissed', function (event) {
    if (/** @type {CustomEvent} */ (event).detail?.overlay !== sheet) return;
    document.getElementById('map-help-toggle')?.focus({ preventScroll: true });
  });

  // These words are about a map with the five panels.
  phoneTabs.onGateChange(function (/** @type {boolean} */ inGate) {
    if (!inGate && controller.isOpen()) controller.close();
  });

  // A Show me hands over to a guide or a panel: the walkthrough waits for
  // next time. After "Where to start" it follows every time; after a link
  // (?intro), not at all. Opened once the key or click that closed the
  // intro has finished: the same Escape would reach the tour's own handler
  // and close it unseen.
  document.addEventListener('snowdesk:map-intro-closed', function (event) {
    const detail = /** @type {CustomEvent} */ (event).detail || {};
    if (detail.choice !== 'start' && detail.choice !== 'close') return;
    if (detail.trigger === 'auto') {
      window.setTimeout(openOwed, 0);
    } else if (detail.trigger === 'replay') {
      window.setTimeout(() => whenPageReady(() => openTour('replay')), 0);
    }
  });

  if (guide.isNew(reading())) writeState(guide.DUE);
  openOwed();

  window.pwaPhoneGuide = Object.freeze({
    open: open,
    isOpen: controller.isOpen,
  });
}());
