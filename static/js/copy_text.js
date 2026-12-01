// @ts-check
/*
 * static/js/copy_text.js — a Copy button for a line of text (SNOW-1606).
 *
 * The /claude/ page's connector address (public/claude/_connector_address.html)
 * has a Copy button beside it. The address itself is plain selectable text in
 * a <code>, so without JavaScript — or in a browser with no Clipboard API — it
 * is copied by hand and nothing is lost. The button is rendered ``hidden`` for
 * that reason, and this module reveals it only where ``navigator.clipboard``
 * can write.
 *
 * A click on any ``[data-action="copy-text"]`` (delegated from the document,
 * so a button drawn later works too) writes its ``data-copy-value`` to the
 * clipboard, swaps its label to "Copied" for RESTORE_MS, then puts the label
 * back. A refused write leaves the label alone: the address is still there
 * to select.
 *
 * Why not static/js/share.js: its shareOrCopy opens the native share sheet
 * first, which is wrong for an address you paste into a settings form.
 *
 * "Copied" is read from #copy-text-strings-template via
 * window.pwaStrings.read(), with the English as the fallback (docs/i18n.md).
 *
 * Markup contract:
 *   [data-action="copy-text"]  the button; ``data-copy-value`` is the text,
 *                              rendered ``hidden`` until this module runs.
 *   #copy-text-strings-template  the strings <template>, key ``copied``.
 */

(function () {
  'use strict';

  var SELECTOR = '[data-action="copy-text"]';
  // How long "Copied" shows before the button's own label comes back.
  var RESTORE_MS = 2000;

  /** @returns {boolean} whether this browser can write to the clipboard. */
  function canCopy() {
    var nav = window.navigator;
    return Boolean(nav && nav.clipboard && typeof nav.clipboard.writeText === 'function');
  }

  /** @returns {Record<string, string>} the module's strings. */
  function strings() {
    return window.pwaStrings.read('copy-text-strings-template', {
      copied: 'Copied',
    });
  }

  /**
   * Copy one button's value and say so on the button.
   *
   * @param {HTMLElement} button The clicked copy button.
   * @returns {Promise<void>} Settles once the label has been swapped (or not).
   */
  function copy(button) {
    var value = button.getAttribute('data-copy-value') || '';
    return window.navigator.clipboard.writeText(value).then(
      function () {
        // The button's own label, kept on it while "Copied" shows, so a
        // second click in that time does not take "Copied" for the label.
        var label = button.getAttribute('data-copy-label');
        if (label === null) {
          label = button.textContent || '';
          button.setAttribute('data-copy-label', label);
        }
        var copied = strings().copied;
        button.textContent = copied;
        // The visually hidden status beside the button, so a screen
        // reader hears "Copied" too: the button's aria-label does not
        // change with its text.
        var status = button.parentElement
          ? button.parentElement.querySelector('[data-copy-status]')
          : null;
        if (status) status.textContent = copied;
        window.setTimeout(function () {
          button.textContent = label || '';
          if (status) status.textContent = '';
          button.removeAttribute('data-copy-label');
        }, RESTORE_MS);
      },
      function () {
        // Refused (permissions, an insecure origin): the text is still
        // there to select by hand, so there is nothing more to do.
      },
    );
  }

  /** Reveal every copy button, where the clipboard can be written. */
  function reveal() {
    if (!canCopy()) return;
    document.querySelectorAll(SELECTOR).forEach(function (button) {
      button.removeAttribute('hidden');
    });
  }

  document.addEventListener('click', function (event) {
    var target = /** @type {Element | null} */ (event.target);
    var button = target && target.closest ? target.closest(SELECTOR) : null;
    if (!button || !canCopy()) return;
    event.preventDefault();
    copy(/** @type {HTMLElement} */ (button));
  });

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', reveal);
  } else {
    reveal();
  }
})();
