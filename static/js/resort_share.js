// @ts-check
/*
 * static/js/resort_share.js — the resort page's Share button (SNOW-1627).
 *
 * The round Share icon beside the resort's name hands the page's address
 * to the platform's share sheet, or copies it, through
 * `window.pwaShare.shareOrCopy` (static/js/share.js, loaded first). The
 * button carries the URL and the title as data attributes
 * (`data-resort-share`, `data-share-title`), so this module reads nothing
 * from the page's location and a test can hand it any document.
 *
 * Only two of shareOrCopy's four outcomes are announced: "copied" (the
 * clipboard has it, and nothing on screen says so) and "failed". A shared
 * or cancelled sheet needs no word. The words are the page's own, rendered
 * hidden beside the button (`[data-share-status="copied"]`, `"failed"`), so
 * this module carries no user-facing string; it shows one for a few
 * seconds in a polite live region.
 *
 * ## Exports (frozen `self.pwaResortShareCore`)
 *
 *   absoluteUrl(href, origin)   → the URL made absolute
 *   statusFor(outcome)          → which status to show, or null
 *   handleClick(event, doc)     → shares when the click was on the button
 */

(function () {
  'use strict';

  /** How long a status line stays up, in ms. */
  var STATUS_MS = 4000;

  /**
   * Make a page-relative URL absolute: a share sheet needs the whole URL.
   *
   * @param {string} href The button's URL.
   * @param {string} origin The page's origin.
   * @returns {string} The absolute URL, or `href` when it cannot be parsed.
   */
  function absoluteUrl(href, origin) {
    try {
      return new URL(href, origin).href;
    } catch (err) {
      return href;
    }
  }

  /**
   * Which status line an outcome shows.
   *
   * @param {string} outcome shareOrCopy's outcome.
   * @returns {?string} "copied", "failed", or null for nothing to say.
   */
  function statusFor(outcome) {
    if (outcome === 'copied' || outcome === 'failed') return outcome;
    return null;
  }

  /**
   * Show one status line beside the button for a few seconds.
   *
   * @param {Document} doc
   * @param {?string} status "copied", "failed", or null.
   */
  function showStatus(doc, status) {
    if (!status) return;
    var line = /** @type {?HTMLElement} */ (
      doc.querySelector('[data-share-status="' + status + '"]')
    );
    if (!line) return;
    var shown = line;
    shown.hidden = false;
    setTimeout(function () {
      shown.hidden = true;
    }, STATUS_MS);
  }

  /**
   * Share the page when a click landed on the Share button.
   *
   * @param {Event} event The click.
   * @param {Document} doc
   * @returns {?Promise<void>} The share in flight, or null when the click
   *   was elsewhere or nothing can share.
   */
  function handleClick(event, doc) {
    var target = /** @type {?Element} */ (event.target);
    var button = target && target.closest ? target.closest('[data-resort-share]') : null;
    if (!button) return null;
    var share = window.pwaShare;
    if (!share) return null;
    var url = absoluteUrl(button.getAttribute('data-resort-share') || '', window.location.origin);
    var title = button.getAttribute('data-share-title') || undefined;
    return share
      .shareOrCopy(url, title)
      .then(function (outcome) {
        showStatus(doc, statusFor(outcome));
      })
      .catch(function () {
        showStatus(doc, 'failed');
      });
  }

  self.pwaResortShareCore = Object.freeze({
    absoluteUrl: absoluteUrl,
    statusFor: statusFor,
    handleClick: handleClick,
  });

  if (typeof document !== 'undefined') {
    document.addEventListener('click', function (event) {
      handleClick(event, document);
    });
  }
})();
