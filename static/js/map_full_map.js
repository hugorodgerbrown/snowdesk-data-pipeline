// @ts-check
/*
 * static/js/map_full_map.js — full map on /map/ (SNOW-1597).
 *
 * Wires the map header's three roundels
 * (public/partials/_map_header_controls.html):
 *
 * - #map-full-toggle flips `data-full-map` on <html>, which hides every map
 *   control (static/css/map.css), sets its own aria-pressed, name and
 *   glyph, keeps the choice in localStorage and has MapLibre measure the
 *   larger container on the next frame.
 * - #map-full-locate presses the map's own #locate-toggle, which full map
 *   hides, so both modes of that roundel (locate, then "download this")
 *   work from the header too.
 * - #map-full-compass is a second compass on the same map
 *   (self.pwaMapCompass.attach), marked `data-rotated` while the map is
 *   turned; CSS draws it only then, and only in full map.
 *
 * The state is restored before the first paint by map.html's inline head
 * script, so this only puts the toggle's name and aria-pressed right at
 * boot. The rules are static/js/map_full_map_core.js's.
 *
 * Publishes `self.pwaMapFullMap` with isOn() and set(on).
 *
 * LOAD ORDER: after map_full_map_core.js, and after map.js and
 * map_compass.js, whose map and attach it reads at parse time; outside the
 * map bundle's contiguous run (no bundle module reads it).
 */
(function mapFullMapInit() {
  'use strict';

  const core = self.pwaMapFullMapCore;
  const toggle = document.getElementById('map-full-toggle');
  if (!core || !toggle) return;

  const root = document.documentElement;
  const strings = self.pwaStrings.read('map-full-map-strings-template', {
    enter: 'Full map',
    exit: 'Show controls',
  });
  const state = window.snowdeskMapState;
  const map = state ? state.map : null;

  /**
   * The reader's storage, or null where reaching it throws.
   *
   * @returns {?Storage} localStorage, or null.
   */
  const storage = () => {
    try {
      return window.localStorage;
    } catch (_e) {
      return null;
    }
  };

  /**
   * Whether full map is on.
   *
   * @returns {boolean} Whether <html> carries the attribute.
   */
  const isOn = () => {
    return root.hasAttribute(core.ATTRIBUTE);
  };

  /**
   * Put the toggle's state and name right for a state.
   *
   * @param {boolean} on Whether full map is on.
   */
  const render = (on) => {
    if (!toggle) return;
    toggle.setAttribute('aria-pressed', on ? 'true' : 'false');
    toggle.setAttribute('aria-label', core.label(on, strings));
  };

  /**
   * Turn full map on or off, and keep the choice.
   *
   * @param {boolean} on Whether full map should be on.
   */
  const set = (on) => {
    root.toggleAttribute(core.ATTRIBUTE, on);
    render(on);
    core.write(storage(), on);
    if (map) window.requestAnimationFrame(() => map.resize());
  };

  toggle.addEventListener('click', () => set(core.next(isOn())));
  render(isOn());

  const locate = document.getElementById('map-full-locate');
  if (locate) {
    locate.addEventListener('click', () => {
      const own = document.getElementById('locate-toggle');
      if (own) own.click();
    });
  }

  const compass = document.getElementById('map-full-compass');
  if (compass && map && self.pwaMapCompass) {
    self.pwaMapCompass.attach(map, compass);
    const mark = () => {
      compass.toggleAttribute('data-rotated', core.isRotated(map.getBearing()));
    };
    map.on('rotate', mark);
    mark();
  }

  self.pwaMapFullMap = Object.freeze({ isOn: isOn, set: set });
})();
