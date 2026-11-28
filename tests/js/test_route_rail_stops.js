/*
 * tests/js/test_route_rail_stops.js — the route panel's eyebrow, Time line
 * and stops (static/js/route_rail.js, route_profile.js and
 * route_point_card.js together, SNOW-1537).
 *
 * The eyebrow names where the route came from; the subtitle carries no
 * time and the Time line under the profile does — a recorded route's total
 * and moving time, a planned route's estimate, nothing on a route with no
 * times. Each stop draws a pause mark on the profile; a tap within 10 px
 * of one selects it — the point header's slot shows the stop card
 * (asserted on the card's state attribute, since jsdom measures no
 * height) and the route cursor moves to the segment holding the stop's
 * coordinate — and a tap on an ordinary point puts the terrain card back.
 * A route with no times draws no marks. The terrain readout shows no time.
 * A trip viewed on the map carries no timing (SNOW-1579), so its panel
 * shows neither the Time line nor a stop mark.
 *
 * The markup is the hooks of templates/includes/_route_rail.html,
 * _route_profile.html, _route_time_line.html and _route_point_card.html.
 */

import { afterEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import '../../static/js/route_cursor_core.js';
import '../../static/js/elevation_profile_core.js';
import '../../static/js/slope_classes_core.js';
import '../../static/js/route_slope_core.js';
import '../../static/js/aspect_wheel_core.js';
import '../../static/js/route_rail_core.js';
import '../../static/js/route_lifts_core.js';
import '../../static/js/route_point_card_core.js';
import '../../static/js/route_profile.js';

document.body.innerHTML = `
  <div id="map">
    <section id="route-rail" data-route-rail hidden>
      <p id="route-rail-eyebrow">Route</p>
      <span data-route-rail-name></span>
      <p data-route-rail-meta></p>
      <div class="relative">
        <svg data-route-rail-lane></svg>
        <div data-route-rail-readout hidden>
          <span data-route-rail-dot></span>
          <span data-route-rail-elevation></span>
          <span data-route-rail-distance></span>
        </div>
      </div>
      <div data-route-rail-ticks></div>
      <template data-route-profile-stop-template>
        <span data-route-profile-stop aria-hidden="true"><span></span><span></span></span>
      </template>
      <p data-route-time-line hidden><span>Time</span><span data-route-time-line-value></span></p>
      <div id="route-point-card" data-route-point-card data-route-point-card-state="unlit">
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
        <div data-route-point-card-stop hidden>
          <p data-route-point-card-stop-title></p>
          <p data-route-point-card-stop-detail></p>
        </div>
      </div>
    </section>
  </div>
`;

window.ResizeObserver = class {
  observe() {}

  disconnect() {}
};

await import('../../static/js/route_point_card.js');
await import('../../static/js/route_rail.js');

const rail = document.getElementById('route-rail');
const lane = rail.querySelector('[data-route-rail-lane]');
const eyebrow = document.getElementById('route-rail-eyebrow');
const meta = rail.querySelector('[data-route-rail-meta]');
const timeLine = rail.querySelector('[data-route-time-line]');
const timeValue = rail.querySelector('[data-route-time-line-value]');
const card = document.getElementById('route-point-card');
const stopCard = card.querySelector('[data-route-point-card-stop]');
const terrain = card.querySelector('[data-route-point-card-terrain]');

// 81 points east along a parallel, climbing then descending; 24 segments.
const COORDINATES = Array.from({ length: 81 }, (_, i) => [
  7.4 + i / 10000,
  46.1,
  i <= 40 ? 1500 + i * 5 : 1700 - (i - 40) * 5,
]);
const LENGTH_M = self.pwaElevationProfileCore.readProfile(COORDINATES).distanceM;

// A stop a quarter of the way along: at point 20, in segment 6 of 24.
const STOP = { lon: COORDINATES[20][0], lat: 46.1, along_m: LENGTH_M / 4, duration_s: 1200 };

/**
 * A routes-GeoJSON feature.
 *
 * @param {object} [overrides] Properties replacing the defaults.
 * @returns {object}
 */
function feature(overrides = {}) {
  return {
    type: 'Feature',
    geometry: { type: 'LineString', coordinates: COORDINATES },
    properties: {
      uuid: '11111111-2222-3333-4444-555555555555',
      name: 'Mont Fort',
      distance_m: 12900,
      ascent_m: 337,
      descent_m: 1906,
      duration_s: 15900,
      source: 'GPX',
      provenance: { kind: 'recorded', creator: 'Suunto' },
      timing_summary: { total_s: 15900, moving_s: 7860, stops: [STOP] },
      slope: { points: [], angles: new Array(24).fill(20) },
      legs: [
        { i: 1, from: 0, to: 11, climbing: true },
        { i: 2, from: 12, to: 23, climbing: false },
      ],
      ...overrides,
    },
  };
}

/** Lay the lane out at 1000 × 96 px, its user space, from the corner. */
function layOutLane() {
  vi.spyOn(lane, 'getBoundingClientRect')
    .mockReturnValue({ left: 0, top: 0, right: 1000, bottom: 96, width: 1000, height: 96 });
}

/**
 * Click the lane at one point.
 *
 * @param {number} clientX
 * @param {number} clientY
 */
function tap(clientX, clientY) {
  lane.dispatchEvent(new MouseEvent('click', { bubbles: true, clientX, clientY }));
}

/** @returns {number} Where the stop's mark sits, px down the lane. */
function stopY() {
  return self.pwaRouteRailCore.profileY(
    self.pwaElevationProfileCore.readProfile(COORDINATES),
    STOP.along_m,
  );
}

afterEach(() => {
  window.pwaRouteRail.close();
  vi.restoreAllMocks();
});

describe('the eyebrow (SNOW-1568)', () => {
  it.each([
    [{ kind: 'skied', day: 'Fri 13 Mar' }, 'Route · Skied Fri 13 Mar'],
    // A feature cached before SNOW-1568 still says recorded.
    [{ kind: 'recorded', creator: 'Suunto' }, 'Route · Uploaded'],
    [{ kind: 'uploaded' }, 'Route · Uploaded'],
    [{ kind: 'sac' }, 'Route · SAC'],
    [{ kind: 'drawn' }, 'Route · Drawn'],
  ])('reads %o as %s', (provenance, label) => {
    window.pwaRouteRail.open(feature({ provenance }));
    expect(eyebrow.textContent).toBe(label);
  });

  it('reads a JSON-encoded provenance', () => {
    window.pwaRouteRail.open(feature({ provenance: '{"kind": "drawn"}' }));
    expect(eyebrow.textContent).toBe('Route · Drawn');
  });
});

describe('the Time line', () => {
  it('shows a recorded route’s total and moving time, and the subtitle none', () => {
    window.pwaRouteRail.open(feature());
    expect(timeLine.hidden).toBe(false);
    expect(timeValue.textContent).toBe('4h25m total · 2h11m moving');
    expect(meta.textContent).toBe('12.9km · 337m ↑ · 1906m ↓');
  });

  it('shows a planned route’s estimate', () => {
    window.pwaRouteRail.open(feature({
      source: 'DRAWN',
      provenance: { kind: 'drawn', creator: '' },
      timing_summary: undefined,
      duration_s: null,
      estimate_s: 19800,
    }));
    expect(timeLine.hidden).toBe(false);
    expect(timeValue.textContent).toBe('≈5h30m estimated');
  });

  it('is hidden on a route with no times', () => {
    window.pwaRouteRail.open(feature({ timing_summary: undefined, duration_s: null }));
    expect(timeLine.hidden).toBe(true);
    expect(timeValue.textContent).toBe('');
  });
});

describe('a trip viewed on the map (SNOW-1579)', () => {
  it('has no Time line and no stop marks: its Feature carries no timing', () => {
    // A recorded route's times showed first, so this is a change, not a
    // panel that never had any.
    window.pwaRouteRail.open(feature());
    const { timing_summary: _timing, duration_s: _duration, uuid: _uuid, provenance: _p, ...rest } =
      feature().properties;
    window.pwaRouteRail.open({
      ...feature(),
      // What apps/trips/views.py `_tour_properties` sends since SNOW-1579.
      properties: {
        ...rest,
        kind: 'route',
        trip_kind: 'tour',
        trip_label: 'Trip · Fri 13 Mar',
        trip_date: '2026-03-13',
        lift_ranges: [],
      },
    });

    expect(eyebrow.textContent).toBe('Trip · Fri 13 Mar');
    expect(timeLine.hidden).toBe(true);
    expect(timeValue.textContent).toBe('');
    expect(rail.querySelectorAll('[data-route-profile-stop]')).toHaveLength(0);
  });
});

describe('stops', () => {
  it('draws a pause mark at each stop, on the outline', () => {
    window.pwaRouteRail.open(feature());
    const marks = rail.querySelectorAll('[data-route-profile-stop]');
    expect(marks).toHaveLength(1);
    expect(parseFloat(marks[0].style.left)).toBeCloseTo(25, 3);
    expect(parseFloat(marks[0].style.top)).toBeCloseTo((stopY() / 96) * 100, 2);
  });

  it('draws no marks on a route with no times', () => {
    window.pwaRouteRail.open(feature({ timing_summary: undefined }));
    expect(rail.querySelectorAll('[data-route-profile-stop]')).toHaveLength(0);
  });

  it('clears the last route’s marks', () => {
    window.pwaRouteRail.open(feature());
    window.pwaRouteRail.open(feature({ timing_summary: { total_s: 60, moving_s: 60, stops: [] } }));
    expect(rail.querySelectorAll('[data-route-profile-stop]')).toHaveLength(0);
  });

  it('selects a stop on a tap within 10 px: the stop card, the cursor on it', () => {
    window.pwaRouteRail.open(feature());
    layOutLane();

    tap(257, stopY() + 6);

    expect(card.getAttribute('data-route-point-card-state')).toBe('stop');
    expect(card.querySelectorAll('[data-route-point-card-state]')).toHaveLength(0);
    expect(stopCard.hidden).toBe(false);
    expect(stopCard.textContent.replace(/\s+/g, ' ').trim()).toBe('Stop 0h20m');
    expect(terrain.classList.contains('invisible')).toBe(true);
    // The cursor moves to the segment holding the stop's [lon, lat]: 6 of
    // 24, points 20 to 23 of 80.
    const index = window.pwaRouteRail.cursor().state().index;
    expect(index).toBe(6);
    const first = COORDINATES[Math.floor((index / 24) * 80)];
    const last = COORDINATES[Math.ceil(((index + 1) / 24) * 80)];
    expect(STOP.lon).toBeGreaterThanOrEqual(first[0]);
    expect(STOP.lon).toBeLessThanOrEqual(last[0]);
  });

  it('selects nothing on a tap more than 10 px away', () => {
    window.pwaRouteRail.open(feature());
    layOutLane();

    tap(262, stopY());

    expect(card.getAttribute('data-route-point-card-state')).toBe('terrain');
    expect(stopCard.hidden).toBe(true);
  });

  it('puts the terrain card back on an ordinary point', () => {
    window.pwaRouteRail.open(feature());
    layOutLane();
    tap(250, stopY());
    expect(card.getAttribute('data-route-point-card-state')).toBe('stop');

    const outline = self.pwaRouteRailCore.profileY(
      self.pwaElevationProfileCore.readProfile(COORDINATES),
      LENGTH_M * 0.6,
    );
    tap(600, outline);

    expect(card.getAttribute('data-route-point-card-state')).toBe('terrain');
    expect(stopCard.hidden).toBe(true);
    expect(terrain.classList.contains('invisible')).toBe(false);
    expect(window.pwaRouteRail.cursor().state().index).toBe(14);
  });

  it('puts the terrain card back on an ordinary point in the stop’s own segment', () => {
    window.pwaRouteRail.open(feature());
    layOutLane();
    tap(250, stopY());

    // 270 px is clear of the mark but still segment 6.
    const outline = self.pwaRouteRailCore.profileY(
      self.pwaElevationProfileCore.readProfile(COORDINATES),
      LENGTH_M * 0.27,
    );
    tap(270, outline);

    expect(window.pwaRouteRail.cursor().state().index).toBe(6);
    expect(card.getAttribute('data-route-point-card-state')).toBe('terrain');
  });

  it('lets the stop go when the cursor is cleared', () => {
    window.pwaRouteRail.open(feature());
    layOutLane();
    tap(250, stopY());

    window.pwaRouteRail.cursor().setIndex(null);

    expect(card.getAttribute('data-route-point-card-state')).toBe('unlit');
    expect(stopCard.hidden).toBe(true);
  });

  it('shows no time in the terrain readout', () => {
    window.pwaRouteRail.open(feature());
    window.pwaRouteRail.cursor().setIndex(3);

    expect(card.getAttribute('data-route-point-card-state')).toBe('terrain');
    expect(terrain.textContent).not.toMatch(/\dh\d\dm/);
  });
});
