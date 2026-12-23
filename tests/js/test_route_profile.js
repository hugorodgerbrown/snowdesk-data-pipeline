/*
 * tests/js/test_route_profile.js — the route profile drawing shared by the
 * map's route panel, the Plan page and the trip page (SNOW-1215,
 * static/js/route_profile.js).
 *
 * The panel's own behaviour is tests/js/test_route_rail.js's; this file
 * holds the module to its contract on a page with no panel at all: read
 * a feature (JSON-encoded properties included), draw the lane and its
 * ticks, place and clear the cursor line — and draw the same thing
 * trip_route_profile.js draws from a page's payload; and (SNOW-1545) the
 * GPX Explorer's highlight of one row's stretch or stop.
 */

import { beforeAll, describe, expect, it } from 'vitest';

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
    <div data-route-rail-readout hidden>
      <span data-route-rail-dot></span>
      <span data-route-rail-elevation></span>
      <span data-route-rail-distance></span>
    </div>
  </div>
  <div data-route-rail-ticks></div>`;

/** @returns {object} A two-leg route, climbing then descending. */
function feature(overrides = {}) {
  const coordinates = Array.from({ length: 81 }, (_, i) => [
    7.4 + i / 10000,
    46.1,
    i <= 40 ? 1500 + i * 5 : 1700 - (i - 40) * 5,
  ]);
  return {
    type: 'Feature',
    geometry: { type: 'LineString', coordinates },
    properties: {
      distance_m: 620,
      slope: { points: [], angles: new Array(24).fill(20) },
      legs: [
        { i: 1, from: 0, to: 11, climbing: true },
        { i: 2, from: 12, to: 23, climbing: false },
      ],
      ...overrides,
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

describe('read', () => {
  it('sizes the cursor from slope.angles, with the route length as the span', () => {
    const read = window.pwaRouteProfile.read(feature());
    expect(read.sampleCount).toBe(24);
    expect(read.legs).toHaveLength(2);
    expect(read.spanM).toBe(620);
  });

  it('reads JSON-encoded properties, as MapLibre hands them back', () => {
    const f = feature();
    f.properties.legs = JSON.stringify(f.properties.legs);
    f.properties.slope = JSON.stringify(f.properties.slope);
    expect(window.pwaRouteProfile.read(f).sampleCount).toBe(24);
  });

  it('sizes from the legs when the route was never sampled', () => {
    expect(window.pwaRouteProfile.read(feature({ slope: undefined })).sampleCount).toBe(24);
  });

  it('reads no legs at all as the outline alone', () => {
    const read = window.pwaRouteProfile.read(feature({ slope: undefined, legs: undefined }));
    expect(read.sampleCount).toBe(0);
    expect(read.legs).toEqual([]);
  });
});

describe('read: lift rides in metres (SNOW-1736)', () => {
  const RIDE = { i: 1, from: 4, to: 7, point_from: 20, point_to: 30, kind: 'gondola' };

  it("places each ride's stations on the profile's own axis", () => {
    const read = window.pwaRouteProfile.read(feature({ lift_ranges: [RIDE] }));
    const coordinates = feature().geometry.coordinates;
    const step = window.pwaElevationProfileCore.haversineM(
      coordinates[0][0], coordinates[0][1], coordinates[1][0], coordinates[1][1],
    );
    expect(read.lifts).toHaveLength(1);
    expect(read.lifts[0].from).toBe(4);
    expect(read.lifts[0].point_from).toBe(20);
    expect(read.lifts[0].from_m).toBeCloseTo(20 * step, 3);
    expect(read.lifts[0].to_m).toBeCloseTo(30 * step, 3);
  });

  it('reads a JSON-encoded ride the same', () => {
    const read = window.pwaRouteProfile.read(feature({ lift_ranges: JSON.stringify([RIDE]) }));
    expect(read.lifts[0].to_m).toBeGreaterThan(read.lifts[0].from_m);
  });

  it('leaves metres off a ride whose coordinate indexes do not hold together', () => {
    const read = window.pwaRouteProfile.read(
      feature({ lift_ranges: [{ ...RIDE, point_to: 500 }] }),
    );
    expect(read.lifts).toHaveLength(1);
    expect(read.lifts[0].from_m).toBeUndefined();
  });

  it('has no rides for a route that rode none', () => {
    expect(window.pwaRouteProfile.read(feature()).lifts).toEqual([]);
  });
});

describe('mount', () => {
  it('returns null for markup with no lane', () => {
    expect(window.pwaRouteProfile.mount(document.createElement('div'), STRINGS)).toBeNull();
  });

  it('draws one fill per leg, the outline, ticks and a label', () => {
    const el = root();
    const view = window.pwaRouteProfile.mount(el, STRINGS);
    const read = window.pwaRouteProfile.read(feature());
    view.draw(read.profile, read.legs, read.sampleCount, read.spanM, 'Mont Fort');

    const legs = el.querySelectorAll('.route-rail-leg');
    expect(Array.from(legs).map((leg) => leg.getAttribute('data-climbing')))
      .toEqual(['true', 'false']);
    expect(el.querySelector('path[fill="none"]')).not.toBeNull();
    expect(el.querySelector('[data-route-rail-ticks]').textContent).toContain('0 m');
    expect(view.lane.getAttribute('aria-label')).toBe('Elevation profile of Mont Fort');
  });

  it('places the cursor line and readout, and clears both', () => {
    const el = root();
    const view = window.pwaRouteProfile.mount(el, STRINGS);
    const read = window.pwaRouteProfile.read(feature());
    view.draw(read.profile, read.legs, read.sampleCount, read.spanM, 'Mont Fort');

    view.cursor(0);
    const line = el.querySelector('[data-route-rail-cursor]');
    expect(line).not.toBeNull();
    expect(Number(line.getAttribute('x1'))).toBeCloseTo((0.5 / 24) * 1000, 1);
    expect(el.querySelector('[data-route-rail-readout]').hidden).toBe(false);

    view.cursor(null);
    expect(el.querySelector('[data-route-rail-cursor]')).toBeNull();
    expect(el.querySelector('[data-route-rail-readout]').hidden).toBe(true);
  });

  it('reads a viewport x back to the sample under it, clamped to the route', () => {
    const el = root();
    const view = window.pwaRouteProfile.mount(el, STRINGS);
    const read = window.pwaRouteProfile.read(feature());
    view.draw(read.profile, read.legs, read.sampleCount, read.spanM, 'Mont Fort');
    view.lane.getBoundingClientRect = () => ({ left: 100, width: 240 });

    expect(view.indexAt(100)).toBe(0);
    expect(view.indexAt(100 + 240 * (5.5 / 24))).toBe(5);
    expect(view.indexAt(10)).toBe(0);
    expect(view.indexAt(900)).toBe(23);
  });

  it('reads no sample before a draw, or on a lane with no width', () => {
    const el = root();
    const view = window.pwaRouteProfile.mount(el, STRINGS);
    expect(view.indexAt(50)).toBeNull();

    const read = window.pwaRouteProfile.read(feature());
    view.draw(read.profile, read.legs, read.sampleCount, read.spanM, 'Mont Fort');
    view.lane.getBoundingClientRect = () => ({ left: 0, width: 0 });
    expect(view.indexAt(50)).toBeNull();
  });

  it('draws no cursor on a route with no legs', () => {
    const el = root();
    const view = window.pwaRouteProfile.mount(el, STRINGS);
    const read = window.pwaRouteProfile.read(feature({ slope: undefined, legs: undefined }));
    view.draw(read.profile, read.legs, read.sampleCount, read.spanM, 'Flat');

    view.cursor(3);
    expect(el.querySelector('[data-route-rail-cursor]')).toBeNull();
    expect(el.querySelectorAll('.route-rail-leg')).toHaveLength(0);
  });
});

describe('the trip pages draw the same profile from a payload', () => {
  beforeAll(async () => {
    document.body.innerHTML = `
      <script type="application/json" id="payload">${JSON.stringify({ route: feature() })}</script>
      <div data-trip-route-profile data-payload="payload" data-name="Mont Fort">${MARKUP}</div>
      <div data-trip-route-profile data-trip-route-scrub data-payload="payload" data-name="Mont Fort" id="scrub">${MARKUP}</div>`;
    await import('../../static/js/trip_route_profile.js');
  });

  it('fills the lane named by data-payload', () => {
    const el = document.querySelector('[data-trip-route-profile]');
    expect(el.querySelectorAll('.route-rail-leg')).toHaveLength(2);
    expect(el.querySelector('svg').getAttribute('aria-label')).toBe('Elevation profile of Mont Fort');
  });
});

/**
 * A pointer event jsdom can dispatch: it has no PointerEvent constructor,
 * so a MouseEvent carries the pointer's id and primacy.
 */
function pointer(type, clientX, pointerId = 1) {
  const event = new MouseEvent(type, { clientX, button: 0, bubbles: true });
  Object.defineProperty(event, 'pointerId', { value: pointerId });
  Object.defineProperty(event, 'isPrimary', { value: true });
  return event;
}

describe('the trip page scrubs its profile (SNOW-1216)', () => {
  /** @returns {{lane: Element, announced: Array}} The scrub profile's lane and its events. */
  function scrubbed() {
    const el = document.getElementById('scrub');
    const lane = el.querySelector('[data-route-rail-lane]');
    lane.getBoundingClientRect = () => ({ left: 0, width: 240, top: 0, height: 80 });
    const announced = [];
    document.addEventListener('trip:route-cursor', (event) => announced.push(event.detail.index));
    return { el, lane, announced };
  }

  it('places the point where the lane is pressed, and moves it with a drag', () => {
    const { el, lane, announced } = scrubbed();

    lane.dispatchEvent(pointer('pointerdown', 10));
    lane.dispatchEvent(pointer('pointermove', 125));
    lane.dispatchEvent(pointer('pointerup', 125));
    lane.dispatchEvent(pointer('pointermove', 230));

    expect(announced).toEqual([1, 12]);
    expect(el.querySelector('[data-route-rail-cursor]')).not.toBeNull();
    expect(el.querySelector('[data-route-rail-readout]').hidden).toBe(false);
  });

  it("ignores another pointer's moves, and leaves the Plan page's profile alone", () => {
    const { lane, announced } = scrubbed();

    lane.dispatchEvent(pointer('pointerdown', 60, 7));
    lane.dispatchEvent(pointer('pointermove', 200, 8));

    expect(announced).toEqual([6]);
    const plain = document.querySelector('[data-trip-route-profile]:not([data-trip-route-scrub])');
    expect(plain.querySelector('[data-route-rail-cursor]')).toBeNull();
  });
});

describe('the GPX Explorer highlights a stretch (SNOW-1545)', () => {
  /** @returns {{el: HTMLElement, view: object, read: object}} A drawn profile. */
  function drawn() {
    const el = root();
    const view = window.pwaRouteProfile.mount(el, STRINGS);
    const read = window.pwaRouteProfile.read(feature());
    view.draw(read.profile, read.legs, read.sampleCount, read.spanM, 'Verbier');
    return { el, view, read };
  }

  it('bands a stretch of segments over the profile', () => {
    const { el, view } = drawn();

    view.highlight({ from: 12, to: 23 });

    const band = el.querySelectorAll('[data-route-profile-highlight]');
    expect(band).toHaveLength(1);
    expect(band[0].tagName.toLowerCase()).toBe('path');
    expect(band[0].getAttribute('class')).toBe('route-profile-highlight');
    // The band starts halfway along the lane, where segment 12 starts.
    expect(band[0].getAttribute('d')).toMatch(/^M500(\.00)? /);
  });

  it('marks a stop as a line across the lane when it has no pause mark', () => {
    const { el, read, view } = drawn();

    view.highlight({ stop: { along_m: read.profile.distanceM / 4 } });

    const line = el.querySelector('[data-route-profile-highlight]');
    expect(line.tagName.toLowerCase()).toBe('line');
    expect(Number(line.getAttribute('x1'))).toBeCloseTo(250, 0);
  });

  it('marks the stop\'s own pause mark active, and clears it', () => {
    const el = document.createElement('div');
    el.innerHTML = MARKUP + '<template data-route-profile-stop-template><span data-route-profile-stop></span></template>';
    document.body.appendChild(el);
    const view = window.pwaRouteProfile.mount(el, STRINGS);
    const read = window.pwaRouteProfile.read(feature());
    const stops = [{ along_m: 100, duration_s: 900 }, { along_m: 400, duration_s: 700 }];
    view.draw(read.profile, read.legs, read.sampleCount, read.spanM, 'Verbier', [], stops);

    view.highlight({ stop: { along_m: 400 } });

    const marks = el.querySelectorAll('[data-route-profile-stop]');
    expect(Array.from(marks).map((m) => m.hasAttribute('data-active'))).toEqual([false, true]);
    expect(el.querySelector('[data-route-profile-highlight]')).toBeNull();
    view.clearHighlight();
    expect(el.querySelector('[data-route-profile-stop][data-active]')).toBeNull();
  });

  it('replaces one highlight with the next, and clears', () => {
    const { el, view } = drawn();

    view.highlight({ from: 0, to: 5 });
    view.highlight({ from: 6, to: 9 });
    expect(el.querySelectorAll('[data-route-profile-highlight]')).toHaveLength(1);

    view.clearHighlight();
    expect(el.querySelectorAll('[data-route-profile-highlight]')).toHaveLength(0);
  });

  it('is cleared by a new draw, and ignores a target it cannot place', () => {
    const { el, read, view } = drawn();

    view.highlight({ from: 0, to: 5 });
    view.draw(read.profile, read.legs, read.sampleCount, read.spanM, 'Verbier');
    expect(el.querySelector('[data-route-profile-highlight]')).toBeNull();

    view.highlight({ from: 'a', to: 5 });
    view.highlight(null);
    expect(el.querySelector('[data-route-profile-highlight]')).toBeNull();
  });
});

describe('a kept line with gaps (SNOW-1732)', () => {
  /** Two stretches of 41 points, the second 0.05° east of the first. */
  function gapped() {
    const f = feature({ breaks: [41], slope: { points: [], angles: new Array(25).fill(20), gaps: [12] } });
    f.geometry.coordinates = f.geometry.coordinates.slice(0, 82).map((p, i) => (
      i < 41 ? p : [p[0] + 0.05, p[1], p[2]]
    ));
    return f;
  }

  it('reads each stretch on its own, the axis the kept length', () => {
    const plain = window.pwaRouteProfile.read(feature());
    const read = window.pwaRouteProfile.read(gapped());

    // No run of the outline crosses the gap.
    expect(read.profile.runs).toHaveLength(2);
    expect(read.profile.runs[0]).toHaveLength(41);
    // The gap (~3.9 km east) adds nothing: the kept line is no longer
    // than the plain one, whose 80 steps are the same as the two stretches' 79.
    expect(read.profile.distanceM).toBeLessThan(plain.profile.distanceM);
    expect(read.profile.runs[1][0].d).toBeCloseTo(read.stretchEndsM[0]);
    expect(read.stretchEndsM).toHaveLength(2);
    expect(read.stretchEndsM[1]).toBeCloseTo(read.profile.distanceM);
    expect(read.breaks).toEqual([41]);
    expect(read.gaps).toEqual([12]);
  });

  it('reads a line with no breaks whole, as before', () => {
    const read = window.pwaRouteProfile.read(feature());

    expect(read.breaks).toEqual([]);
    expect(read.gaps).toEqual([]);
    expect(read.stretchEndsM).toEqual([read.profile.distanceM]);
  });

  it('places a lift ride\'s stations in kept metres', () => {
    const f = gapped();
    f.properties.legs = [{ i: 1, from: 0, to: 24, climbing: true }];
    f.properties.lift_ranges = [
      { i: 1, from: 14, to: 20, point_from: 50, point_to: 60, kind: 'chair', duration_s: 300 },
    ];
    const read = window.pwaRouteProfile.read(f);

    expect(read.lifts[0].from_m).toBeCloseTo(read.profile.runs[1][9].d);
    expect(read.lifts[0].to_m).toBeCloseTo(read.profile.runs[1][19].d);
  });
});
