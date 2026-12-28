// @ts-check
/*
 * static/js/phone_guide_core.js — whether the walkthrough of the phone's
 * menus opens by itself, and when (SNOW-1756, SNOW-1771). Pure:
 * static/js/phone_guide.js reads the page and the device and asks
 * static/js/map_help.js to open it.
 *
 * ONE KEY PER DEVICE, KEY, with two values:
 *
 *   due    the first-launch intro opened here by itself, on a phone with the
 *          bar by subject, so this reader is new: they are owed the
 *          walkthrough.
 *   shown  the walkthrough has been shown. Nothing opens by itself again.
 *
 * No value, but the intro already seen, is in the installed app a reader who
 * knew the first bar: they are owed the walkthrough too (SNOW-1771; "The bar
 * has changed" until then). A browser never had the first bar, and its intro
 * is the homepage, which a link to the map passes by. So there, no value is a
 * reader to walk through the menus, intro or not (SNOW-1768).
 *
 * Exports (frozen `self.pwaPhoneGuideCore`): KEY, DUE, SHOWN, isNew(input),
 * cardFor(input).
 */
(function phoneGuideCoreInit() {
  'use strict';

  const KEY = 'snowdesk.phone-tabs.introduced';
  const DUE = 'due';
  const SHOWN = 'shown';

  /** @typedef {'tour'} PhoneGuideCard */

  /**
   * @typedef {Object} GuideInput
   * @property {boolean} inGate The phone's bar by subject is drawn.
   * @property {boolean} installed The installed app, not a browser.
   * @property {string|null} state KEY's value.
   * @property {boolean} introSeen The device has seen the first-launch intro.
   * @property {boolean} introOpen The intro is up now.
   */

  /**
   * Whether the intro on screen makes this a new reader, to be marked DUE.
   *
   * @param {GuideInput} input
   * @returns {boolean}
   */
  function isNew(input) {
    return input.inGate && input.introOpen && !input.introSeen && input.state === null;
  }

  /**
   * What opens by itself now: 'tour', the walkthrough, or null for nothing.
   *
   * @param {GuideInput & { linked: boolean, busy: boolean }} input `linked`:
   *   the address opened something. `busy`: something is over the map.
   * @returns {PhoneGuideCard|null}
   */
  function cardFor(input) {
    if (!input.inGate || input.introOpen || input.linked || input.busy) return null;
    if (input.state === DUE) return 'tour';
    if (input.state !== null) return null;
    if (!input.installed) return 'tour';
    return input.introSeen ? 'tour' : null;
  }

  self.pwaPhoneGuideCore = Object.freeze({ KEY, DUE, SHOWN, isNew, cardFor });
}());
