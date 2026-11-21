/*
 * tests/js/test_route_profile_lifts.js — a lift ride on the route profile
 * (static/js/route_profile.js, SNOW-994).
 *
 * A route that rode a lift reads its `lift_ranges` with its legs, JSON-
 * encoded or not; the lane draws a teal fill and outline over each ride,
 * over the leg fills; and the partial's "Lift" key shows only while a
 * ride is drawn — a route without one hides it again.
 */

import { describe, expect, it } from 'vitest';

import '../../static/js/i18n_strings.js';
import '../../static/js/elevation_profile_core.js';
import '../../static/js/route_rail_core.js';
import '../../static/js/route_lifts_core.js';
import '../../static/js/route_profile.js';

const STRINGS = {
  'unit-m': '%(value)s m',
  'unit-km': '%(value)s km',
  'lane-label': 'Elevation profile of %(name)s',
};

const MARKUP = `
  <div class="relative">
    <svg data-route-rail-lane></svg>
  </div>
  <div data-route-rail-ticks></div>
  <p data-route-profile-lift-key hidden>Lift</p>`;

const RIDE = { i: 1, from: 2, to: 9, point_from: 7, point_to: 30, kind: 'gondola', duration_s: 360 };

/** @returns {object} A climbing route of 24 segments, its ride given. */
function feature(lifts) {
  const coordinates = Array.from({ length: 81 }, (_, i) => [7.4 + i / 10000, 46.1, 1500 + i * 5]);
  return {
    type: 'Feature',
    geometry: { type: 'LineString', coordinates },
    properties: {
      distance_m: 620,
      slope: { points: [], angles: new Array(24).fill(20) },
      legs: [{ i: 1, from: 0, to: 23, climbing: true }],
      ...(lifts === undefined ? {} : { lift_ranges: lifts }),
    },
  };
}

/** @returns {HTMLElement} A fresh profile root. */
function root() {
  const el = document.createElement('div');
  el.innerHTML = MARKUP;
  document.body.appendChild(el);
  return el;
}

/** Draw `f` into a fresh root and return the root. */
function drawn(f) {
  const el = root();
  const view = window.pwaRouteProfile.mount(el, STRINGS);
  const read = window.pwaRouteProfile.read(f);
  view.draw(read.profile, read.legs, read.sampleCount, read.spanM, 'Day', read.lifts);
  return el;
}

describe('route_profile.js lift rides', () => {
  it('reads the rides, JSON-encoded too', () => {
    expect(window.pwaRouteProfile.read(feature([RIDE])).lifts).toHaveLength(1);
    const encoded = feature(JSON.stringify([RIDE]));
    expect(window.pwaRouteProfile.read(encoded).lifts[0].kind).toBe('gondola');
  });

  it('draws a teal fill and outline over each ride, over the legs', () => {
    const el = drawn(feature([RIDE]));
    const lane = el.querySelector('[data-route-rail-lane]');
    const fill = lane.querySelector('.route-rail-lift');
    const outline = lane.querySelector('.route-rail-lift-outline');
    expect(fill).not.toBeNull();
    expect(outline).not.toBeNull();
    const order = Array.from(lane.children);
    expect(order.indexOf(fill)).toBeGreaterThan(order.indexOf(lane.querySelector('.route-rail-leg')));
    expect(el.querySelector('[data-route-profile-lift-key]').hidden).toBe(false);
  });

  it('keeps the Lift key hidden for a route without a ride', () => {
    const el = drawn(feature(undefined));
    expect(el.querySelector('.route-rail-lift')).toBeNull();
    expect(el.querySelector('[data-route-profile-lift-key]').hidden).toBe(true);
  });

  it('hides the key again when the next route drawn has none', () => {
    const el = root();
    const view = window.pwaRouteProfile.mount(el, STRINGS);
    const ridden = window.pwaRouteProfile.read(feature([RIDE]));
    view.draw(ridden.profile, ridden.legs, ridden.sampleCount, ridden.spanM, 'A', ridden.lifts);
    const plain = window.pwaRouteProfile.read(feature(undefined));
    view.draw(plain.profile, plain.legs, plain.sampleCount, plain.spanM, 'B', plain.lifts);
    expect(el.querySelector('[data-route-profile-lift-key]').hidden).toBe(true);
  });
});
