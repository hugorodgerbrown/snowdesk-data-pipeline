// @ts-check
/*
 * static/js/storm_panels.js — open and close the weather map's roundel panels.
 *
 * templates/weather_site/_weather_map.html renders a column of roundels on
 * the map (Hugo, 20 Dec 2026: map first). Two of them, Layers and Map key,
 * each open a roundel panel (docs/design-system.md, rule 6): an overlay sheet
 * rendered `hidden`, named by the roundel's aria-controls.
 *
 * One panel is open at a time. A tap on a roundel opens its panel and
 * closes the other; a second tap closes it. The panel's × (the
 * includes/_sheet_header.html button, data-action="storm-panel-close") and
 * Escape close it too, and give focus back to its roundel. The roundel of
 * the open panel carries aria-expanded="true", which also inverts it.
 *
 * A closed panel stays in the page, so storm_map.js and storm_wind.js find
 * the switches and sliders inside it and apply the saved choices on load.
 *
 * Each slider's value shows in an <output data-storm-readout for="<id>"> at
 * its row end, as "50 %" (Hugo, 20 Dec 2026: read a moved slider against its
 * default, which the track ticks). The page renders the default; a move, and
 * opening the panel (storm_map.js and storm_wind.js may have set a saved
 * value since), write it again.
 *
 * Markup contract:
 *   [data-storm-panel-toggle="<name>"]  a roundel; aria-controls names its panel.
 *   #<aria-controls>                    the toggle's panel (an
 *                                       includes/_overlay_sheet.html sheet),
 *                                       `hidden` while closed.
 *   [data-action="storm-panel-close"]   a close button inside a panel.
 *   output[data-storm-readout][for]     a slider's value, "<n> %".
 *   [data-action="storm-layers-reset"]  the Layers panel's Reset button.
 *
 * Reset (SNOW-1713) clears this device's saved Layers choices, under the
 * keys storm_map.js and storm_wind.js export, and reloads the page. The
 * page then renders the current defaults (set by staff on the admin's
 * Defaults page) and every module applies them through its usual path.
 */

(function () {
  'use strict';

  /**
   * Return the panel a roundel opens.
   *
   * @param {Document} doc
   * @param {Element} toggle
   * @returns {HTMLElement | null}
   */
  function panelFor(doc, toggle) {
    var id = toggle.getAttribute('aria-controls') || '';
    return id ? doc.getElementById(id) : null;
  }

  /**
   * Return the roundel that opens a panel.
   *
   * @param {Document} doc
   * @param {Element} panel
   * @returns {HTMLElement | null}
   */
  function toggleFor(doc, panel) {
    return /** @type {HTMLElement | null} */ (
      doc.querySelector('[data-storm-panel-toggle][aria-controls="' + panel.id + '"]')
    );
  }

  /**
   * Close every open panel.
   *
   * @param {Document} doc
   * @param {boolean} refocus  give focus back to the closed panel's roundel.
   */
  function closeAll(doc, refocus) {
    doc.querySelectorAll('[data-storm-panel-toggle]').forEach(function (each) {
      var panel = panelFor(doc, /** @type {HTMLElement} */ (each));
      if (!panel || panel.hasAttribute('hidden')) return;
      panel.setAttribute('hidden', '');
      var toggle = toggleFor(doc, panel);
      if (toggle) {
        toggle.setAttribute('aria-expanded', 'false');
        if (refocus) toggle.focus();
      }
    });
  }

  /**
   * Write each slider readout in `root` from its slider's value.
   *
   * @param {Document} doc
   * @param {ParentNode} root
   */
  function syncReadouts(doc, root) {
    root.querySelectorAll('output[data-storm-readout]').forEach(function (each) {
      var input = /** @type {HTMLInputElement | null} */ (doc.getElementById(each.getAttribute('for') || ''));
      if (input) each.textContent = input.value + ' %';
    });
  }

  /**
   * Clear this device's saved Layers choices, then reload.
   *
   * The keys come from the modules that keep them, so they cannot drift;
   * a module the page did not load has nothing to clear.
   *
   * @param {function(): void} reload  reloads the page.
   */
  function reset(reload) {
    var map = self.pwaStormMapCore;
    var wind = self.pwaStormWind;
    /** @type {string[]} */
    var keys = [];
    if (map) keys.push(map.LAYERS_KEY, map.FADE_KEY, map.REGIONS_KEY);
    if (wind) keys.push(wind.STRENGTH_KEY);
    keys.forEach(function (key) {
      try {
        self.localStorage.removeItem(key);
      } catch (error) {
        // Storage off: nothing was kept.
      }
    });
    reload();
  }
  /**
   * Open one panel, closing any other.
   *
   * @param {Document} doc
   * @param {Element} toggle
   */
  function open(doc, toggle) {
    var panel = panelFor(doc, toggle);
    if (!panel) return;
    closeAll(doc, false);
    panel.removeAttribute('hidden');
    toggle.setAttribute('aria-expanded', 'true');
    syncReadouts(doc, panel);
  }

  /**
   * Wire the roundels, the × buttons and Escape.
   *
   * @param {Document} doc
   */
  function init(doc) {
    doc.addEventListener('click', function (event) {
      var target = /** @type {Element | null} */ (event.target);
      if (!target || !target.closest) return;
      var toggle = target.closest('[data-storm-panel-toggle]');
      if (toggle) {
        if (toggle.getAttribute('aria-expanded') === 'true') {
          closeAll(doc, false);
        } else {
          open(doc, toggle);
        }
        return;
      }
      if (target.closest('[data-action="storm-panel-close"]')) {
        closeAll(doc, true);
        return;
      }
      if (target.closest('[data-action="storm-layers-reset"]')) {
        reset(function () {
          self.location.reload();
        });
      }
    });
    doc.addEventListener('keydown', function (event) {
      if (event.key === 'Escape') closeAll(doc, true);
    });
    doc.addEventListener('input', function (event) {
      var target = /** @type {HTMLInputElement | null} */ (event.target);
      if (!target || !target.id) return;
      var readout = doc.querySelector('output[data-storm-readout][for="' + target.id + '"]');
      if (readout && readout.parentNode) syncReadouts(doc, readout.parentNode);
    });
  }

  self.pwaStormPanels = Object.freeze({ init: init, open: open, closeAll: closeAll, syncReadouts: syncReadouts, reset: reset });

  if (typeof document !== 'undefined') {
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', function () {
        init(document);
      });
    } else {
      init(document);
    }
  }
})();
