/*
 * tests/js/test_route_point_card_lift.js — the point card on a lift ride
 * (static/js/route_point_card.js, SNOW-994).
 *
 * Inside one of the route's lift ranges, both ends inclusive, the card
 * shows the lift card in place of the wheel and the terrain lines: "Lift ·
 * Gondola" (or "Lift" while the kind is unknown) and the two stations'
 * heights with the time on the lift, in the shared duration rule. The
 * terrain parts go invisible rather than hidden, so the slot keeps its
 * height; outside the range they come back.
 *
 * The markup is the hooks of templates/includes/_route_point_card.html.
 */

import { beforeEach, describe, expect, it } from 'vitest';

import '../../static/js/i18n_strings.js';
import '../../static/js/route_cursor_core.js';
import '../../static/js/elevation_profile_core.js';
import '../../static/js/slope_classes_core.js';
import '../../static/js/route_slope_core.js';
import '../../static/js/aspect_wheel_core.js';
import '../../static/js/route_rail_core.js';
import '../../static/js/route_lifts_core.js';
import '../../static/js/route_point_card_core.js';

document.body.innerHTML = `
  <div id="map">
    <div id="route-point-card" data-route-point-card>
      <button type="button" data-route-point-card-clear aria-label="Clear the point">
        <span data-route-point-card-wheel></span>
      </button>
      <dl data-route-point-card-terrain>
        <dd data-route-point-card-headline></dd>
        <dd data-route-point-card-ground></dd>
      </dl>
      <div data-route-point-card-lift hidden>
        <p data-route-point-card-lift-title></p>
        <p data-route-point-card-lift-detail></p>
      </div>
    </div>
  </div>
`;

await import('../../static/js/route_point_card.js');

const card = document.getElementById('route-point-card');
const terrain = card.querySelector('[data-route-point-card-terrain]');
const lift = card.querySelector('[data-route-point-card-lift]');
const title = card.querySelector('[data-route-point-card-lift-title]');
const detail = card.querySelector('[data-route-point-card-lift-detail]');
const clearButton = card.querySelector('[data-route-point-card-clear]');

// Five stored points north, climbing from 1,520 m to 2,210 m and on.
const coordinates = [
  [7.0, 46.0, 1450],
  [7.0, 46.001, 1520],
  [7.0, 46.002, 1900],
  [7.0, 46.003, 2210],
  [7.0, 46.004, 2180],
];

/**
 * Attach a route with one ride over segments 2 to 5.
 *
 * @param {?string} kind The ride's kind.
 * @returns {object} The cursor.
 */
function attach(kind) {
  const cursor = self.pwaRouteCursorCore.createRouteCursor(8);
  const profile = self.pwaElevationProfileCore.readProfile(coordinates);
  window.pwaRoutePointCard.attach({
    cursor,
    slope: null,
    coordinates,
    profile,
    sampleCount: 8,
    lifts: self.pwaRouteLiftsCore.ranges({
      lift_ranges: [{ i: 1, from: 2, to: 5, point_from: 1, point_to: 3, kind, duration_s: 380 }],
    }),
  });
  return cursor;
}

describe('route_point_card.js on a lift ride', () => {
  beforeEach(() => {
    window.pwaRoutePointCard.detach();
  });

  it('shows the lift card, its kind and its two lines', () => {
    const cursor = attach('gondola');
    cursor.setIndex(3);
    expect(lift.hidden).toBe(false);
    expect(title.textContent).toBe('Lift · Gondola');
    expect(detail.textContent).toBe('1,520 m → 2,210 m · 0h06m');
    expect(terrain.classList.contains('invisible')).toBe(true);
    expect(clearButton.classList.contains('invisible')).toBe(true);
  });

  it('says just Lift while the kind is unknown', () => {
    const cursor = attach(null);
    cursor.setIndex(2);
    expect(title.textContent).toBe('Lift');
  });

  it('holds at both ends of the range, inclusive', () => {
    const cursor = attach('chair_lift');
    cursor.setIndex(2);
    expect(lift.hidden).toBe(false);
    cursor.setIndex(5);
    expect(lift.hidden).toBe(false);
    expect(title.textContent).toBe('Lift · Chairlift');
  });

  it('puts the terrain card back outside the ride', () => {
    const cursor = attach('drag_lift');
    cursor.setIndex(4);
    cursor.setIndex(6);
    expect(lift.hidden).toBe(true);
    expect(title.textContent).toBe('');
    expect(terrain.classList.contains('invisible')).toBe(false);
    expect(clearButton.classList.contains('invisible')).toBe(false);
  });

  it('clears to the unlit card with no point', () => {
    const cursor = attach('cable_car');
    cursor.setIndex(3);
    cursor.setIndex(null);
    expect(lift.hidden).toBe(true);
    expect(clearButton.disabled).toBe(true);
  });
});
