// @ts-check
/*
 * static/js/suunto_older.js — "Import old trips"' count and button
 * (SNOW-1670).
 *
 * suunto/older.html lists the reader's older Suunto workouts, each with a
 * tick box, in one form. This keeps the bar under it in step with the
 * ticks:
 *
 *   - "N chosen" ([data-suunto-older-count]) shows the number ticked, and
 *     is hidden at 0;
 *   - the submit button (#suunto-older-import) reads "Import N", or
 *     "Import" at 0, when it is also disabled.
 *
 * Listens for `change` on the document, so the rows "Show older" swaps in
 * (htmx) count without being wired one by one. Without this file the
 * button reads "Import" and still submits.
 *
 * Every visible string comes from #suunto-older-strings-template via
 * window.pwaStrings.read(), with the English as the fallback.
 * public/base.html loads static/js/i18n_strings.js before this file.
 */

(function () {
  'use strict';

  var FORM_SELECTOR = '[data-testid="suunto-older-form"]';
  var BOX_SELECTOR = 'input[type="checkbox"][name="workout"]';

  /**
   * @typedef {{chosen: string, importN: string, import: string}} OlderStrings
   */

  /** @returns {OlderStrings} the page's strings. */
  function strings() {
    return self.pwaStrings.read('suunto-older-strings-template', {
      chosen: '%(count)s chosen',
      importN: 'Import %(count)s',
      import: 'Import',
    });
  }

  /**
   * Bring the count and the button in line with the ticked boxes.
   *
   * @param {Element} form
   * @param {OlderStrings} STRINGS
   */
  function update(form, STRINGS) {
    var count = 0;
    form.querySelectorAll(BOX_SELECTOR).forEach(function (box) {
      var input = /** @type {HTMLInputElement} */ (box);
      if (input.checked && !input.disabled) {
        count += 1;
      }
    });
    var label = /** @type {HTMLElement | null} */ (
      form.querySelector('[data-suunto-older-count]')
    );
    if (label) {
      label.textContent = self.pwaStrings.interpolate(STRINGS.chosen, {
        count: count,
      });
      label.hidden = count === 0;
    }
    var button = /** @type {HTMLButtonElement | null} */ (
      form.querySelector('#suunto-older-import')
    );
    if (button) {
      button.textContent = count
        ? self.pwaStrings.interpolate(STRINGS.importN, { count: count })
        : STRINGS.import;
      button.disabled = count === 0;
    }
  }

  /** Wire the page: once now, then on every tick. */
  function init() {
    var form = document.querySelector(FORM_SELECTOR);
    if (!form) {
      return;
    }
    var STRINGS = strings();
    update(form, STRINGS);
    document.addEventListener('change', function (event) {
      var target = /** @type {Element | null} */ (event.target);
      if (form && target && target.matches && target.matches(BOX_SELECTOR)) {
        update(form, STRINGS);
      }
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
