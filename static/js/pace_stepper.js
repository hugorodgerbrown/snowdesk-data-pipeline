// @ts-check
/*
 * static/js/pace_stepper.js — the pace editor's − and + (SNOW-1650).
 *
 * apps/accounts/templates/accounts/partials/_pace_settings.html renders
 * each rate as a number input with a − and a + beside it, hidden until
 * this runs, and an "≈ <span data-pace-mph>…</span> m/h" line. This shows
 * the buttons, steps the input by 0.1 within range on a press, and keeps
 * the m/h in step as the input changes, typed or stepped. The arithmetic is
 * static/js/pace_stepper_core.js. Without script the inputs save the same.
 */

(function () {
  'use strict';

  /** @param {Element} row */
  function wire(row) {
    var core = self.pwaPaceStepperCore;
    var input = /** @type {HTMLInputElement | null} */ (row.querySelector('[data-pace-input]'));
    var mph = row.querySelector('[data-pace-mph]');
    if (!input || !core) return;
    var field = input;

    function show() {
      var value = core.metresPerHour(parseFloat(field.value));
      if (mph && value !== null) mph.textContent = String(value);
    }

    row.querySelectorAll('[data-pace-step]').forEach(function (button) {
      var direction = Number(button.getAttribute('data-pace-step'));
      button.removeAttribute('hidden');
      button.addEventListener('click', function () {
        field.value = core.step(parseFloat(field.value), direction).toFixed(1);
        show();
      });
    });
    field.addEventListener('input', show);
    show();
  }

  function init() {
    document.querySelectorAll('[data-pace-editor] [data-pace-row]').forEach(wire);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
