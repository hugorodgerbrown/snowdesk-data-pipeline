// @ts-check
/*
 * static/js/map_full_map.js — full map on /map/ (SNOW-1597).
 *
 * Wires the map header's three roundels
 * (public/partials/_map_header_controls.html):
 *
 * - #map-full-toggle flips `data-full-map` on <html>, which hides every map
 *   control (static/css/map.css), sets its own aria-pressed (CSS picks the
 *   glyph; its name stays "Full map"), keeps the choice in localStorage and has MapLibre measure the
 *   larger container on the next frame.
 * - #map-full-locate presses the map's own #locate-toggle, which full map
 *   hides, so both modes of that roundel (locate, then "download this")
 *   work from the header too.
 * - #map-full-compass is a second compass on the same map
 *   (self.pwaMapCompass.attach), marked `data-rotated` while the map is
 *   turned; CSS draws it only then, and only in full map.
 * - #map-full-credits-toggle, the (i) in the map's corner (SNOW-1605),
 *   shows the map data credits beside it: open when full map turns on or
 *   boots on, folded by the reader's own pan or zoom, flipped by a tap.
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
   * Put the toggle's aria-pressed right for a state. Its name, "Full map",
   * is the template's and never changes: aria-pressed alone says the state.
   *
   * @param {boolean} on Whether full map is on.
   */
  const render = (on) => {
    if (!toggle) return;
    toggle.setAttribute('aria-pressed', on ? 'true' : 'false');
  };

  // SNOW-1605: the corner (i) that holds the map data credits in full map.
  // Its aria-expanded is the state; CSS shows the credits beside it.
  const credits = document.getElementById('map-full-credits-toggle');

  /**
   * Move the credits on by one event (map_full_map_core.js's creditsOpen).
   *
   * @param {'enter'|'tap'|'move'|'exit'} event What happened.
   * @param {{user?: boolean}} [detail] For a move, whether the reader made it.
   */
  const creditsOn = (event, detail) => {
    if (!credits) return;
    const open = credits.getAttribute('aria-expanded') === 'true';
    const next = core.creditsOpen(event, open, detail);
    if (next !== open) credits.setAttribute('aria-expanded', next ? 'true' : 'false');
  };

  /**
   * Turn full map on or off, and keep the choice.
   *
   * @param {boolean} on Whether full map should be on.
   */
  const set = (on) => {
    root.toggleAttribute(core.ATTRIBUTE, on);
    render(on);
    creditsOn(on ? 'enter' : 'exit');
    core.write(storage(), on);
    if (map) window.requestAnimationFrame(() => map.resize());
  };

  toggle.addEventListener('click', () => set(core.next(isOn())));
  render(isOn());
  if (isOn()) creditsOn('enter');

  if (credits) credits.addEventListener('click', () => creditsOn('tap'));
  if (map) {
    // A move carries originalEvent only when the reader made it (a drag, a
    // pinch, a wheel); Locate me, the compass and a search's fly-to don't.
    map.on('movestart', (/** @type {{originalEvent?: Event}} */ e) => {
      creditsOn('move', { user: !!(e && e.originalEvent) });
    });
  }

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
