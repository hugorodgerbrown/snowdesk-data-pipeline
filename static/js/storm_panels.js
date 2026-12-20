// @ts-check
/*
 * static/js/storm_panels.js — open and close the weather map's roundel panels.
 *
 * templates/weather_site/_weather_map.html renders a column of roundels on
 * the map (Hugo, 20 Dec 2026: map first). Two of them, Layers and Map key,
 * each open a roundel panel (docs/design-system.md, rule 6): a section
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
 * Markup contract:
 *   [data-storm-panel-toggle="<name>"]  a roundel; aria-controls names its panel.
 *   [data-storm-panel="<name>"]         a panel, `hidden` while closed.
 *   [data-action="storm-panel-close"]   a close button inside a panel.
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
    var name = toggle.getAttribute('data-storm-panel-toggle') || '';
    return /** @type {HTMLElement | null} */ (doc.querySelector('[data-storm-panel="' + name + '"]'));
  }

  /**
   * Return the roundel that opens a panel.
   *
   * @param {Document} doc
   * @param {Element} panel
   * @returns {HTMLElement | null}
   */
  function toggleFor(doc, panel) {
    var name = panel.getAttribute('data-storm-panel') || '';
    return /** @type {HTMLElement | null} */ (
      doc.querySelector('[data-storm-panel-toggle="' + name + '"]')
    );
  }

  /**
   * Close every open panel.
   *
   * @param {Document} doc
   * @param {boolean} refocus  give focus back to the closed panel's roundel.
   */
  function closeAll(doc, refocus) {
    doc.querySelectorAll('[data-storm-panel]').forEach(function (panel) {
      if (panel.hasAttribute('hidden')) return;
      panel.setAttribute('hidden', '');
      var toggle = toggleFor(doc, panel);
      if (toggle) {
        toggle.setAttribute('aria-expanded', 'false');
        if (refocus) toggle.focus();
      }
    });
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
      if (target.closest('[data-storm-panel] [data-action="storm-panel-close"]')) {
        closeAll(doc, true);
      }
    });
    doc.addEventListener('keydown', function (event) {
      if (event.key === 'Escape') closeAll(doc, true);
    });
  }

  self.pwaStormPanels = Object.freeze({ init: init, open: open, closeAll: closeAll });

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
