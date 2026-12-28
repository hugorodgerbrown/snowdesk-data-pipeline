// @ts-check
/*
 * static/js/phone_guide.js — how to use the map with the phone's bar by
 * subject: the cards of public/partials/_phone_guide.html (SNOW-1756).
 *
 *   - ONE SHEET, THREE CONTENTS, each a <template>: `panels` (a line for each
 *     tab, which opens it), `controls` and `moved`. A MapSheet card, so it is
 *     in the overlay registry and closes as every sheet does.
 *   - ONCE BY ITSELF. phone_guide_core.js decides which, if any: after the
 *     first-launch intro, on the next load where that one was a guide or a
 *     link, and never over something open. It is decided as this runs, before
 *     base.html's install prompts, which wait while a card is up.
 *   - FROM THE "?" at any time (map_help_menu.js), which records nothing.
 *   - BACK closes it, through a CloseWatcher, as it does a panel.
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

  /** @typedef {'panels'|'controls'|'moved'} PhoneGuideCard */

  // Anything here on screen is a tour or a guide under way.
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
   * Open a card. Nothing outside the gate: the words are about the bar.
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

  /** Open the card this device is owed, if there is one and nothing is up. */
  function openOwed() {
    const arrival = self.pwaMapIntroCore.ARRIVAL;
    const card = guide.cardFor(Object.assign(reading(), {
      linked: self.pwaMapIntroCore.isDeepLink(arrival.search, arrival.hash),
      busy: busy(),
    }));
    if (card && open(card, 'auto')) writeState(guide.SHOWN);
  }

  sheet.addEventListener('click', function (event) {
    const target = event.target instanceof Element ? event.target : null;
    const line = target?.closest('[data-phone-guide-tab]');
    const asked = line?.getAttribute('data-phone-guide-tab');
    if (!asked || !phoneTabs.isTab(asked)) return;
    const tab = /** @type {'avalanche'|'weather'|'terrain'|'routes'|'saved'} */ (asked);
    emit('map.phone_guide.chosen', { choice: tab });
    controller.close();
    // Once this click has finished, or the panel would take it for one
    // outside itself and close.
    window.setTimeout(() => window.pwaPhoneTabs?.select(tab), 0);
  });

  // × leaves the keyboard on a button that has just gone.
  document.addEventListener('overlay:dismissed', function (event) {
    if (/** @type {CustomEvent} */ (event).detail?.overlay !== sheet) return;
    document.getElementById('map-help-toggle')?.focus({ preventScroll: true });
  });

  phoneTabs.onGateChange(function (/** @type {boolean} */ inGate) {
    if (!inGate && controller.isOpen()) controller.close();
  });

  // A Show me hands over to a guide or a panel: the card waits for next time.
  // Opened once the key or click that closed the intro has finished: the same
  // Escape would reach this sheet's own handler and close the card unseen.
  document.addEventListener('snowdesk:map-intro-closed', function (event) {
    const choice = /** @type {CustomEvent} */ (event).detail?.choice;
    if (choice === 'start' || choice === 'close') window.setTimeout(openOwed, 0);
  });

  if (guide.isNew(reading())) writeState(guide.DUE);
  openOwed();

  window.pwaPhoneGuide = Object.freeze({
    open: open,
    isOpen: controller.isOpen,
  });
}());
