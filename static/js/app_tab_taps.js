// @ts-check
/*
 * static/js/app_tab_taps.js — count taps on the bar by subject (SNOW-1758).
 *
 * Emits `map.tab.tapped` for each tap on a tab of the bar
 * (templates/includes/_phone_tabbar.html), on every page that carries it:
 *
 *   - `tab`    — avalanche / weather / terrain / routes / saved;
 *   - `opens`  — whether the tap opens a panel. False for the open tab on
 *                the map, whose tap closes its panel;
 *   - `on_map` — whether the bar was the map's (buttons) or another page's
 *                (links to the map);
 *   - `bar`    — always "subject". The bar it replaced sent "app" until
 *                SNOW-1778, and the two are told apart by it.
 *
 * It carries no day, place or object. window.pwaTelemetry applies the
 * usage-data preference, as it does to every other event.
 *
 * The listener runs in the CAPTURE phase: phone_tabs.js moves
 * `aria-expanded` in its own click handler, and the tab open before the tap
 * is what says whether the tap opens or closes.
 */
(function appTabTapsInit() {
  'use strict';

  document.addEventListener(
    'click',
    function (event) {
      var target = event.target instanceof Element ? event.target : null;
      var tapped = target ? target.closest('[data-app-tab]') : null;
      var bar = tapped ? tapped.closest('[data-phone-tabbar]') : null;
      if (!tapped || !bar) return;
      var onMap = bar.hasAttribute('data-phone-tabbar-on-map');
      window.pwaTelemetry?.emit('map.tab.tapped', {
        tab: tapped.getAttribute('data-app-tab'),
        opens: !(onMap && tapped.getAttribute('aria-expanded') === 'true'),
        on_map: onMap,
        bar: 'subject',
      });
    },
    true,
  );
}());
