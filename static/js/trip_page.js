// @ts-check
/*
 * static/js/trip_page.js — the trip's own page: Rename and the status line
 * (SNOW-1570).
 *
 * The page is the one home for a plan and a trip
 * (apps/trips/templates/trips/trip.html). Almost everything on it is
 * htmx or a plain link; this module does the two things neither can:
 *
 *   - RENAME, in the title row's "…" menu (`data-trip-page-rename`,
 *     trips/partials/_trip_page_menu_items.html; SNOW-1584 moved it there
 *     from the action row), opens the details card's
 *     Edit in place (`details[data-trip-edit]`,
 *     trips/partials/_trip_details_card.html) and focuses the trip's name.
 *     Opening the <details> fires its `toggle`, which the meeting picker
 *     reads to measure its map (static/js/trip_meeting_picker.js).
 *   - THE STATUS LINE (#trip-page-status, trips/partials/_trip_actions.html)
 *     says when an action was refused. htmx swaps nothing for a 4xx, so a
 *     refused Upload GPX (`[data-trip-page-upload]`, a menu item since
 *     SNOW-1584) would otherwise look as if nothing had happened. Upload
 *     GPX's success is an HX-Redirect. The line is `hidden` while it is
 *     empty. (Save to my routes, which also wrote here, went in
 *     SNOW-1738.)
 *
 * Every string comes from the page's #trip-page-strings-template, read
 * with window.pwaStrings.read() (tox -e i18n-lint); the English
 * fallbacks below are only what a missing template leaves.
 *
 * ## Exports (frozen `self.pwaTripPage`)
 *
 *   openEdit(doc)            → whether the Edit in place was found and opened
 *   announce(message, doc)   → writes the status line
 *   messageFor(kind, status) → the string key for a refusal
 *
 * Tested in tests/js/test_trip_page.js.
 */

(function () {
  'use strict';

  var STRINGS = self.pwaStrings
    ? self.pwaStrings.read('trip-page-strings-template', {
      'upload-failed': "That file couldn't be used. It must be a .gpx file.",
    })
    : {};

  /**
   * Open the details card's Edit in place and focus the trip's name.
   *
   * @param {Document} [doc] The document; the page's own by default.
   * @returns {boolean} Whether the Edit in place was there to open.
   */
  function openEdit(doc) {
    var d = doc || document;
    var panel = d.querySelector('details[data-trip-edit]');
    if (!(panel instanceof HTMLDetailsElement)) return false;
    panel.open = true;
    var name = panel.querySelector('input[name="name"]');
    if (name instanceof HTMLInputElement) {
      name.focus();
      name.select();
    }
    if (typeof panel.scrollIntoView === 'function') {
      panel.scrollIntoView({ block: 'start', behavior: 'smooth' });
    }
    return true;
  }

  /**
   * Write a message in the page's status line.
   *
   * @param {string} message The message, already translated.
   * @param {Document} [doc] The document; the page's own by default.
   * @returns {void}
   */
  function announce(message, doc) {
    var d = doc || document;
    var line = d.getElementById('trip-page-status');
    if (!line) return;
    // textContent, never innerHTML: the line holds prose only. Hidden
    // until it has something to say, so an empty line leaves no gap.
    line.textContent = message;
    line.hidden = !message;
  }

  /**
   * Name the string a refused action is reported with.
   *
   * Only Upload GPX is reported here; any other kind names no string.
   *
   * @param {string} kind `'upload'`.
   * @param {number} status The HTTP status, or 0 when the request never
   *   arrived. Every refusal of an upload reads the same.
   * @returns {string} A key of the strings template, or ''.
   */
  function messageFor(kind, status) {
    return kind === 'upload' ? 'upload-failed' : '';
  }

  /**
   * Which of this page's actions an htmx element belongs to, if any.
   *
   * @param {?Element} elt The element htmx reports the request for.
   * @returns {string} `'upload'` or ''.
   */
  function kindOf(elt) {
    if (!elt) return '';
    return elt.closest('[data-trip-page-upload]') ? 'upload' : '';
  }

  /**
   * Report a refused or lost request in the status line.
   *
   * @param {Event} event An `htmx:responseError` or `htmx:sendError`.
   * @returns {void}
   */
  function onRefusal(event) {
    var detail = /** @type {CustomEvent} */ (event).detail || {};
    var elt = detail.elt instanceof Element ? detail.elt : null;
    var kind = kindOf(elt);
    if (!kind) return;
    var status = detail.xhr ? detail.xhr.status : 0;
    announce(STRINGS[messageFor(kind, status)] || '');
  }

  self.pwaTripPage = Object.freeze({
    openEdit: openEdit,
    announce: announce,
    messageFor: messageFor,
  });

  if (typeof document === 'undefined') return;

  document.addEventListener('click', function (event) {
    var target = event.target;
    if (!(target instanceof Element)) return;
    if (!target.closest('[data-trip-page-rename]')) return;
    event.preventDefault();
    openEdit();
  });
  document.addEventListener('htmx:responseError', onRefusal);
  document.addEventListener('htmx:sendError', onRefusal);
})();
