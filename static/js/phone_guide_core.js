// @ts-check
/*
 * static/js/phone_guide_core.js — which card about the phone's bar opens by
 * itself, and when (SNOW-1756). Pure: static/js/phone_guide.js reads the
 * page and the device and opens it.
 *
 * ONE KEY PER DEVICE, KEY, with two values:
 *
 *   due    the first-launch intro opened here by itself, on a phone with the
 *          bar by subject, so this reader is new: they are owed "One map,
 *          five panels".
 *   shown  a card has been shown. Nothing opens by itself again.
 *
 * No value, but the intro already seen, is a reader who knew the first bar:
 * they get the note that says where things went.
 *
 * Exports (frozen `self.pwaPhoneGuideCore`): KEY, DUE, SHOWN, isNew(input),
 * cardFor(input).
 */
(function phoneGuideCoreInit() {
  'use strict';

  const KEY = 'snowdesk.phone-tabs.introduced';
  const DUE = 'due';
  const SHOWN = 'shown';

  /** @typedef {'panels'|'controls'|'moved'} PhoneGuideCard */

  /**
   * @typedef {Object} GuideInput
   * @property {boolean} inGate The phone's bar by subject is drawn.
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
   * The card to open by itself now, or null for none.
   *
   * @param {GuideInput & { linked: boolean, busy: boolean }} input `linked`:
   *   the address opened something. `busy`: something is over the map.
   * @returns {PhoneGuideCard|null}
   */
  function cardFor(input) {
    if (!input.inGate || input.introOpen || input.linked || input.busy) return null;
    if (input.state === DUE) return 'panels';
    if (input.state === null && input.introSeen) return 'moved';
    return null;
  }

  self.pwaPhoneGuideCore = Object.freeze({ KEY, DUE, SHOWN, isNew, cardFor });
}());
