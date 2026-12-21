/*
 * tests/js/test_route_profile_risk.js — the day's risk marks on the route
 * profile (static/js/route_profile.js, SNOW-1723).
 *
 * A band behind the outline on each stretch over elevated or high-risk
 * ground, with a key per class drawn. A caller that passes none — the trip
 * page, the Plan page and the GPX Explorer — draws as it did before.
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
  <p data-route-profile-risk-key="elevated" hidden>Elevated risk</p>
  <p data-route-profile-risk-key="high" hidden>High risk</p>`;

/** @returns {object} A climbing route of 24 segments. */
function feature() {
  const coordinates = Array.from({ length: 81 }, (_, i) => [7.4 + i / 10000, 46.1, 1500 + i * 5]);
  return {
    type: 'Feature',
    geometry: { type: 'LineString', coordinates },
    properties: {
      distance_m: 620,
      slope: { points: [], angles: new Array(24).fill(20) },
      legs: [{ i: 1, from: 0, to: 23, climbing: true }],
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

describe('route_profile.js risk marks', () => {
  /** Draw the route with `risk` through `view`. */
  const draw = (view, risk) => {
    const read = window.pwaRouteProfile.read(feature());
    view.draw(read.profile, read.legs, read.sampleCount, read.spanM, 'Day', [], [], risk);
  };
  const keys = (el) => Array.from(el.querySelectorAll('[data-route-profile-risk-key]'))
    .filter((key) => !key.hidden).map((key) => key.dataset.routeProfileRiskKey);

  it('draws a band per stretch, over the fills and behind the outline', () => {
    const el = root();
    const view = window.pwaRouteProfile.mount(el, STRINGS);
    draw(view, [{ from: 2, to: 6, risk: 'high' }, { from: 9, to: 9, risk: 'elevated' }]);
    const children = Array.from(view.lane.children);
    const bands = children.filter((child) => child.classList.contains('route-rail-risk'));
    expect(bands.map((band) => band.dataset.risk)).toEqual(['high', 'elevated']);
    const outline = children.findIndex((child) => child.getAttribute('stroke') === 'currentColor');
    expect(children.indexOf(bands[0])).toBeGreaterThan(children.indexOf(view.lane.querySelector('.route-rail-leg')));
    expect(children.indexOf(bands[1])).toBeLessThan(outline);
    expect(keys(el)).toEqual(['elevated', 'high']);
  });

  it('keys only the classes drawn, and clears both on the next draw', () => {
    const el = root();
    const view = window.pwaRouteProfile.mount(el, STRINGS);
    draw(view, [{ from: 2, to: 6, risk: 'high' }]);
    expect(keys(el)).toEqual(['high']);
    draw(view, undefined);
    expect(keys(el)).toEqual([]);
    expect(view.lane.querySelector('.route-rail-risk')).toBeNull();
  });

  it('draws as before for a caller that passes none', () => {
    const el = root();
    const view = window.pwaRouteProfile.mount(el, STRINGS);
    draw(view, []);
    const withNone = view.lane.innerHTML;
    const read = window.pwaRouteProfile.read(feature());
    view.draw(read.profile, read.legs, read.sampleCount, read.spanM, 'Day');
    expect(view.lane.innerHTML).toBe(withNone);
  });
});
