// @ts-check
/*
 * static/js/app_tab_taps.js — count taps on the installed app's tab bar
 * (SNOW-1758).
 *
 * Emits `map.tab.tapped` for each tap on a tab of the bar
 * (templates/includes/_app_tabbar.html), on every page that carries it:
 *
 *   - `tab`    — map / today / saved / help;
 *   - `opens`  — whether the tap opens a panel. False for Map, and for the
 *                lit tab on the map, whose tap closes its panel;
 *   - `on_map` — whether the bar was the map's (buttons) or another page's
 *                (links to the map);
 *   - `bar`    — "app", so a later bar's taps can be told from these.
 *
 * It carries no day, place or object. window.pwaTelemetry applies the
 * usage-data preference, as it does to every other event.
 *
 * The listener runs in the CAPTURE phase: static/js/app_tabbar.js moves
 * `aria-current` in its own click handler, and the tab lit before the tap is
 * what says whether the tap opens or closes.
 */
(function appTabTapsInit() {
  'use strict';

  document.addEventListener(
    'click',
    function (event) {
      var target = event.target instanceof Element ? event.target : null;
      var tapped = target ? target.closest('[data-app-tab]') : null;
      var bar = tapped ? tapped.closest('[data-app-tabbar]') : null;
      if (!tapped || !bar) return;
      var tab = tapped.getAttribute('data-app-tab');
      var onMap = bar.hasAttribute('data-app-tabbar-on-map');
      var closes = onMap && tapped.hasAttribute('aria-current');
      window.pwaTelemetry?.emit('map.tab.tapped', {
        tab: tab,
        opens: tab !== 'map' && !closes,
        on_map: onMap,
        bar: 'app',
      });
    },
    true,
  );
}());
