/*
 * static/js/trip_share.js — the organiser's Share controls (SNOW-821).
 *
 * Clicks delegated off `document`, so none needs a closure over the
 * rendered page. The uuid rides on each button, exactly as the route
 * row's own Share does — which is why SNOW-834 could put the same Share on
 * every organised row of the trips list without this module learning that
 * the list exists. It reads what a control carries, not where it sits.
 *
 * ## What is NOT written here
 *
 * The native share sheet and its three outcomes, and the clipboard fallback
 * behind them, are `window.pwaShare`'s (`static/js/share.js`) — shared
 * unchanged with the bulletin page and the routes panel. A second copy of
 * that logic would drift, and the outcome it would drift on is the fiddly
 * one: a user who CANCELLED the sheet has declined, so telling them a link
 * was copied contradicts them.
 *
 * Only the clipboard outcome says anything, for that reason. A share sheet
 * that opened is on screen and needs no announcement.
 *
 * ## Rotation is not confirmed here
 *
 * Pressing Share on a trip that already has a live link ROTATES it, which
 * stops a link already sent to a group chat working. On the trips list that
 * is stated on the card itself (`_trip_card.html`'s title on Share trip)
 * rather than in a `confirm()`: a modal on the primary action of the
 * surface would be asked and dismissed every time, which is how a warning
 * stops being read. SNOW-1584 removed Stop sharing: a trip's link runs out
 * on its own the day after the trip, and rotating is the only way to kill
 * one sooner.
 *
 * ## The track's own link (SNOW-1572)
 *
 * On a recorded trip Share offers Share trip and Share track. Share track
 * (`data-trip-track-share`) mints the track's link on the GPX Explorer from
 * the page's `data-trip-track-share-url` template and hands it to the same
 * share sheet. The two are one handler, told apart by the attributes in
 * `TRIP` and `TRACK`. Their strings are the trip's own: a link copied, or
 * not made, reads the same for either.
 *
 * ## Exports (frozen `self.pwaTripShareCore`)
 *
 *   shareUrlFor(uuid)   → the mint endpoint's path
 *
 * A pure string builder, so they are unit-tested directly
 * (tests/js/test_trip_share.js) without a browser or a server. The URL
 * TEMPLATE comes from the page (`data-trip-share-url`), because a JS module
 * must not know how this project spells its URLs.
 */

(function () {
  'use strict';

  // The English fallbacks are the only copy of these strings a reader of
  // this file can see, so they double as documentation of what each key
  // means. `i18n_strings.js` is loaded first by the page, in document
  // order, so `self.pwaStrings` is here — the same unguarded read
  // `routes.js` makes.
  var STRINGS = self.pwaStrings.read('trip-share-strings-template', {
    'share-copied': 'Link copied.',
    'share-failed': "That link couldn't be created. Try again.",
  });

  /**
   * Build the mint endpoint's URL for one trip.
   *
   * @param {string} template The `__UUID__`-templated path from the page.
   * @param {string} uuid
   * @returns {string}
   */
  function shareUrlFor(template, uuid) {
    if (!template || !uuid) return '';
    return String(template).replace('__UUID__', uuid);
  }

  /**
   * Read the page's CSRF token.
   *
   * @returns {string}
   */
  function csrfToken() {
    var field = document.querySelector('input[name="csrfmiddlewaretoken"]');
    return field ? field.value : '';
  }

  // The toast group this module speaks through, where a page renders one.
  // A GROUP and not two ids: toasts in a group share one screen position
  // (`fixed bottom-4 left-1/2`), so showing one means hiding the rest —
  // see the `group` parameter of templates/includes/_toast.html.
  var TOAST_GROUP = '[data-toast-group="trip"]';

  /**
   * Show one of the page's own toasts, hiding the rest of its group first.
   *
   * `hidden` is declared after `flex` in the compiled stylesheet and so
   * beats it, which is why hiding is one class added and not a pair
   * swapped — the same idiom `overlays.js` hides every other overlay with.
   *
   * @param {HTMLElement} toast
   * @param {string} message
   * @returns {void}
   */
  function showToast(toast, message) {
    document.querySelectorAll(TOAST_GROUP).forEach(function (other) {
      if (other !== toast) other.classList.add('hidden');
    });
    var body = toast.querySelector('[data-toast-body]');
    if (body) body.textContent = message;
    toast.classList.remove('hidden');
    toast.classList.add('flex');
  }

  /**
   * Say what happened, in whichever surface the page gives for saying it.
   *
   * Two surfaces because there are two pages. The trips list (SNOW-834)
   * renders a toast per kind, since a row's Share has no prose beside it to
   * write into. The trip's own page renders none: its status line under
   * the title (#trip-page-status) already says how an action went, and
   * adding a toast for two messages would be a second notification system
   * on a page with none.
   *
   * The paragraph ignores `kind` — it is prose, and prose is not coloured.
   *
   * @param {string} message
   * @param {string} kind `'success'` or `'error'`.
   * @returns {void}
   */
  function announce(message, kind) {
    var toast = document.querySelector(
      TOAST_GROUP + '[data-kind="' + kind + '"]'
    );
    if (toast) {
      showToast(/** @type {HTMLElement} */ (toast), message);
      return;
    }
    var host = document.querySelector('[data-testid="trip-share-state"]');
    if (host) {
      host.textContent = message;
      // SNOW-1570: the trip page's status line is hidden while empty.
      /** @type {HTMLElement} */ (host).hidden = false;
    }
  }

  /**
   * The attributes one kind of link is wired by: the trip page's own, or
   * (SNOW-1572) its track's on the GPX Explorer.
   *
   * @typedef {object} ShareKind
   * @property {string} share The Share control's attribute, holding a uuid.
   * @property {string} shareUrl The root's mint URL template attribute.
   */

  /** @type {ShareKind} */
  var TRIP = {
    share: 'data-trip-share',
    shareUrl: 'data-trip-share-url',
  };

  /** @type {ShareKind} */
  var TRACK = {
    share: 'data-trip-track-share',
    shareUrl: 'data-trip-track-share-url',
  };

  /**
   * Handle a click on Share (or, SNOW-1572, Share track).
   *
   * @param {MouseEvent} event
   * @param {ShareKind} kind
   * @returns {boolean} Whether this click was a share of this kind.
   */
  function handleShareClick(event, kind) {
    var control = event.target.closest('[' + kind.share + ']');
    if (!control) return false;
    if (!window.pwaShare) return true;

    var root = document.querySelector('[' + kind.shareUrl + ']');
    var url = shareUrlFor(
      root ? root.getAttribute(kind.shareUrl) : '',
      control.getAttribute(kind.share)
    );
    if (!url) return true;

    window.pwaShare
      .createShare(url, csrfToken())
      .then(function (shareUrl) {
        return window.pwaShare.shareOrCopy(shareUrl);
      })
      .then(function (outcome) {
        if (outcome === 'copied') announce(STRINGS['share-copied'], 'success');
        else if (outcome === 'failed') announce(STRINGS['share-failed'], 'error');
      })
      .catch(function () {
        announce(STRINGS['share-failed'], 'error');
      });

    return true;
  }

  self.pwaTripShareCore = Object.freeze({
    shareUrlFor: shareUrlFor,
  });

  if (typeof document !== 'undefined') {
    document.addEventListener('click', function (event) {
      if (handleShareClick(event, TRIP)) return;
      handleShareClick(event, TRACK);
    });
  }
})();
