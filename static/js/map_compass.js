// @ts-check
/*
 * static/js/map_compass.js — the map's compass (SNOW-1449; any map since
 * SNOW-1543).
 *
 * The roundel directly under the zoom roundel at the top of the bottom-left
 * stack (public/partials/_map_compass.html), for every reader and in both
 * views, flat and 3-D. It is always shown, north-up or not, so the reader
 * always knows which way the map faces; a map turned by a two-finger twist
 * or a right-drag otherwise gives no sign that it has turned, nor a way back
 * that does not take the same gesture. (SNOW-1449 hid it at north; Hugo
 * asked for it always, 6 Nov 2026.)
 *
 * The needle points north, so it turns against the map's bearing, on every
 * `rotate`. A press eases the map back to north and leaves the tilt alone,
 * so a 3-D view stays tilted. At north a press is harmless: the ease has
 * nowhere to go.
 *
 * Publishes `self.pwaMapCompass.attach(map, button)`, which binds one
 * compass to one map and returns its detach. The GPX Explorer calls it on
 * each map it draws (static/js/explorer.js, SNOW-1543).
 *
 * LOAD ORDER: on /map/ it also attaches at parse time, to the map it reads
 * from window.snowdeskMapState, so it loads after map.js; outside the map
 * bundle's contiguous run (nothing in the bundle reads it), after
 * map_zoom_control.js, whose roundel it sits under. A page with no
 * #map-compass at parse time (the explorer's, until a result is drawn) is
 * left alone.
 */
(function mapCompassInit() {
  'use strict';

  const EASE_MS = 400;

  /**
   * Bind a compass to a map: the needle follows the bearing, and a press
   * turns the map back to north.
   *
   * @param {any} map A MapLibre map.
   * @param {HTMLElement} button The compass's `<button>`.
   * @returns {() => void} Removes both listeners.
   */
  function attach(map, button) {
    const needle = /** @type {?SVGElement} */ (button.querySelector('[data-compass-needle]'));

    /** Turn the needle against the map's bearing, so it points north. */
    const render = () => {
      if (needle) needle.style.transform = `rotate(${-map.getBearing()}deg)`;
    };

    const onClick = () => {
      map.easeTo({ bearing: 0, duration: EASE_MS });
    };

    map.on('rotate', render);
    render();
    button.addEventListener('click', onClick);

    return () => {
      map.off('rotate', render);
      button.removeEventListener('click', onClick);
    };
  }

  self.pwaMapCompass = Object.freeze({ attach });

  const button = document.getElementById('map-compass');
  if (!button) return;
  const state = window.snowdeskMapState;
  const map = state ? state.map : null;
  if (map) attach(map, button);
})();
