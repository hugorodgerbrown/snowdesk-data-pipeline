// @ts-check
/*
 * static/js/app_tab_taps.js — count taps on the installed app's tab bar
 * (SNOW-1758).
 *
 * Emits `map.tab.tapped` for each tap on a tab of the bar
 * (templates/includes/_app_tabbar.html), on every page that carries it:
 *
 *   - `tab`    — map / today / saved / help, or on the bar by subject
 *                (_phone_tabbar.html, SNOW-1754) avalanche / weather /
 *                terrain / routes / saved;
 *   - `opens`  — whether the tap opens a panel. False for Map, and for the
 *                lit tab on the map, whose tap closes its panel;
 *   - `on_map` — whether the bar was the map's (buttons) or another page's
 *                (links to the map);
 *   - `bar`    — "app" for the first bar, "subject" for the second.
 *
 * It carries no day, place or object. window.pwaTelemetry applies the
 * usage-data preference, as it does to every other event.
 *
 * The listener runs in the CAPTURE phase: static/js/app_tabbar.js moves
 * `aria-current` in its own click handler, as phone_tabs.js moves
 * `aria-expanded`, and the tab lit before the tap is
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
      var subject = bar.hasAttribute('data-phone-tabbar');
      var onMap = bar.hasAttribute(subject ? 'data-phone-tabbar-on-map' : 'data-app-tabbar-on-map');
      var lit = subject ? tapped.getAttribute('aria-expanded') === 'true' : tapped.hasAttribute('aria-current');
      var closes = onMap && lit;
      window.pwaTelemetry?.emit('map.tab.tapped', {
        tab: tab,
        opens: tab !== 'map' && !closes,
        on_map: onMap,
        bar: subject ? 'subject' : 'app',
      });
    },
    true,
  );
}());
