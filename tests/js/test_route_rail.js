/*
 * tests/js/test_route_rail.js — the route rail's DOM half
 * (static/js/route_rail.js, SNOW-1018; one rail since SNOW-1065).
 *
 * The subtitle is the routes list's meta line (SNOW-1065), with no time
 * since SNOW-1537 (tests/js/test_route_rail_stops.js has the Time line). Points only (2026-10-02): a tap on
 * the profile's top line — loosely — places the point, a tap down in the
 * fill does not, and nothing hovers or presses a leg. A sideways drag
 * from anywhere on the profile scrubs the point (2026-10-19). A placed
 * point draws the cursor line with a dot on the outline and its
 * elevation and distance beside it, moving to the line's left when they
 * would not fit. The × always closes the route. Around it: one path per
 * leg with its direction, an unsampled route still cut into legs, a
 * pending share without its menu (SNOW-1095: it has no item it could
 * use), the rail outliving a sheet opened over it, Delete confirming
 * before it posts.
 *
 * SNOW-1733: Share line (the line's one permanent link, titled with its
 * name), Share trip under it on the organiser's trip, Stop sharing while
 * the link is live, and a line opened from its own link: read-only, with
 * its times and who recorded it, and its Save a copy in the claim slot.
 *
 * SNOW-1562: a tour, addressed by the URLs its feature carries — its
 * eyebrow, its menu for the organiser and a participant, and its Share.
 *
 * SNOW-1563: Trip notes — a plan's Add trip notes on any day (its
 * feature's `urls.notes`), opening the Trip notes sheet by the trip's uuid;
 * a trip's notes and one row per observation filed for it, a row focusing
 * the map; none of it on a route.
 *
 * Hugo, 2026-11-26: Add observation, for anyone on the trip (its feature's
 * `trip_uuid`): the report flow with the trip and its box, the panel
 * closed for the placing and asked back (`snowdesk:trip-panel-return`) on
 * a cancel or when the report sheet closes; a participant sees it without
 * the trip notes CTA.
 *
 * The markup below is the hooks of templates/includes/_route_rail.html;
 * tests/public/test_route_rail.py holds the partial itself to them.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import '../../static/js/route_cursor_core.js';
import '../../static/js/elevation_profile_core.js';
import '../../static/js/slope_classes_core.js';
import '../../static/js/route_slope_core.js';
import '../../static/js/route_rail_core.js';
import '../../static/js/route_risk_core.js';
import '../../static/js/route_profile.js';

const UUID = '11111111-2222-3333-4444-555555555555';

document.body.innerHTML = `
  <div id="map">
    <section id="route-rail" data-route-rail hidden
             data-route-rename-url-template="/routes/partials/__UUID__/rename/"
             data-route-share-url-template="/l/route/__UUID__/share/"
             data-route-stop-url-template="/l/route/__UUID__/stop/"
             data-route-delete-url-template="/routes/partials/__UUID__/delete/"
             data-route-plan-trip-url="/trips/new/">
      <div data-row-renameable>
        <h2 id="route-rail-eyebrow">Route</h2>
        <p data-route-rail-title>
          <span data-row-label data-route-rail-name></span>
        </p>
        <input data-row-rename-input hidden>
        <div data-route-rail-actions>
          <div data-overflow-menu>
            <ul role="menu">
              <li><button role="menuitem" data-route-rail-centre>Zoom to route</button></li>
              <li data-route-rail-zoom-point-item hidden><button role="menuitem" data-route-rail-zoom-point>Zoom to point</button></li>
              <li data-route-rail-trip-page-item hidden><a role="menuitem" data-route-rail-trip-page>Open the trip</a></li>
              <li data-route-rail-owner aria-hidden="true"></li>
              <li data-route-rail-owner><a role="menuitem" data-route-rail-plan-trip>Plan a trip</a></li>
              <li data-route-rail-owner data-route-rail-share-item><button role="menuitem" data-route-rail-share>Share line</button></li>
              <li data-route-rail-owner data-route-rail-share-trip-item><button role="menuitem" data-route-rail-share-trip>Share trip</button></li>
              <li data-route-rail-owner data-route-rail-stop-item><button role="menuitem" data-route-rail-stop>Stop sharing</button></li>
              <li data-route-rail-owner aria-hidden="true"></li>
              <li data-route-rail-owner><button role="menuitem" data-row-rename data-route-rename="">Rename</button></li>
              <li data-route-rail-owner><button role="menuitem" data-route-rail-delete>Delete</button></li>
            </ul>
          </div>
        </div>
        <button type="button" data-route-rail-close aria-label="Close the route profile"></button>
        <p data-route-rail-meta></p>
        <a data-route-rail-link hidden href="#"><span data-route-rail-link-label></span></a>
        <div data-route-rail-claim hidden></div>
        <div data-route-rail-trip-notes hidden>
          <div data-route-rail-tour-notes hidden>
            <p data-route-rail-tour-notes-text></p>
            <ul data-route-rail-tour-observations></ul>
          </div>
          <div data-route-rail-trip-observe hidden>
            <button type="button" data-action="route-rail-trip-observe">Add observation</button>
          </div>
          <div data-route-rail-trip-notes-add hidden>
            <button type="button" data-action="route-rail-trip-notes">Add trip notes</button>
          </div>
          <div data-route-rail-trip-notes-edit hidden>
            <button type="button" data-action="route-rail-trip-notes">Edit trip notes</button>
          </div>
        </div>
      </div>
      <div>
        <svg data-route-rail-lane></svg>
        <div data-route-rail-readout hidden>
          <span data-route-rail-dot></span>
          <span data-route-rail-elevation></span>
          <span data-route-rail-distance></span>
        </div>
      </div>
      <div data-route-rail-ticks></div>
      <form data-route-rail-csrf hidden>
        <input type="hidden" name="csrfmiddlewaretoken" value="tok">
      </form>
    </section>
  </div>
  <div id="other-sheet" data-overlay hidden></div>
  <div id="report-sheet" hidden></div>
  <template id="route-rail-observation-template">
    <li><button type="button" data-trip-observation><span data-trip-observation-label></span></button></li>
  </template>
`;

// jsdom has no ResizeObserver. A stub that records each observed element
// and its callback, so a test can fire a size change by hand.
const observed = [];
window.ResizeObserver = class {
  constructor(callback) {
    this.callback = callback;
  }

  observe(target) {
    observed.push({ target, callback: this.callback });
  }

  disconnect() {}
};

await import('../../static/js/route_rail.js');

const rail = document.getElementById('route-rail');
const mapEl = document.getElementById('map');
const sheet = document.getElementById('other-sheet');
const meta = rail.querySelector('[data-route-rail-meta]');
const lane = rail.querySelector('[data-route-rail-lane]');
const readout = rail.querySelector('[data-route-rail-readout]');
const dot = rail.querySelector('[data-route-rail-dot]');
const elevationLabel = rail.querySelector('[data-route-rail-elevation]');
const distanceLabel = rail.querySelector('[data-route-rail-distance]');

/**
 * Lay the lane out at 1000 × 80 px from the viewport's corner. The test
 * route's outline is then 75 px down at both ends and 5 px down at the
 * middle, its top.
 */
function layOutLane() {
  vi.spyOn(lane, 'getBoundingClientRect')
    .mockReturnValue({ left: 0, top: 0, right: 1000, bottom: 80, width: 1000, height: 80 });
}

/**
 * Fire a mouse or pointer event on an element of the lane.
 *
 * @param {string} type The event type.
 * @param {number} clientX The pointer's x.
 * @param {number} clientY The pointer's y.
 * @param {Element} [target] What was pressed. Defaults to the lane.
 * @param {string} [pointerType] For a pointer event, 'mouse' or 'touch'.
 */
function onLane(type, clientX, clientY, target = lane, pointerType = 'mouse') {
  const event = new MouseEvent(type, { bubbles: true, clientX, clientY, buttons: 1 });
  Object.defineProperty(event, 'pointerType', { value: pointerType });
  Object.defineProperty(event, 'pointerId', { value: 7 });
  target.dispatchEvent(event);
}

/**
 * A 24-segment route: a climb over segments 0-11 and a descent over 12-23.
 *
 * @param {object} [overrides] Properties replacing the defaults.
 * @returns {object} A routes-GeoJSON feature.
 */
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
      uuid: UUID,
      name: 'Mont Fort',
      distance_m: 620,
      ascent_m: 200,
      descent_m: 200,
      slope: { points: [], angles: new Array(24).fill(20) },
      legs: [
        { i: 1, from: 0, to: 11, climbing: true },
        { i: 2, from: 12, to: 23, climbing: false },
      ],
      ...overrides,
    },
  };
}

/** @returns {Array<SVGPathElement>} The leg fills currently drawn. */
function legPaths() {
  return Array.from(rail.querySelectorAll('.route-rail-leg'));
}

beforeEach(() => {
  sheet.setAttribute('hidden', '');
});

/**
 * The menu items a reader can see, by their visible label.
 *
 * @returns {Array<string>}
 */
function visibleMenuItems() {
  return Array.from(rail.querySelectorAll('[role="menuitem"]'))
    .filter((item) => !item.closest('li').hidden)
    .map((item) => item.textContent.trim());
}

/**
 * Press Escape the way a keyboard does: on the focused element, bubbling
 * through the document to the window.
 *
 * @param {Element} [target] Where focus is. Defaults to the body.
 */
function pressEscape(target = document.body) {
  target.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
}

afterEach(() => {
  window.pwaRouteRail.close();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('open', () => {
  it('shows the rail and lifts the map’s bottom chrome', () => {
    expect(window.pwaRouteRail.open(feature())).toBe(true);

    expect(rail.hidden).toBe(false);
    expect(mapEl.hasAttribute('data-route-rail-open')).toBe(true);
    expect(window.pwaRouteRail.isOpen()).toBe(true);
  });

  it('draws one path per leg, marked with its direction', () => {
    window.pwaRouteRail.open(feature());

    expect(legPaths().map((p) => p.getAttribute('data-climbing'))).toEqual([
      'true',
      'false',
    ]);
    // A drawing only: nothing to press or focus (2026-10-02).
    for (const path of legPaths()) {
      expect(path.hasAttribute('role')).toBe(false);
      expect(path.hasAttribute('tabindex')).toBe(false);
      expect(path.hasAttribute('aria-pressed')).toBe(false);
    }
  });

  it('writes the name and the routes list’s meta line, with no time', () => {
    // SNOW-1537: the time is the Time line's, under the profile.
    window.pwaRouteRail.open(
      feature({ ascent_m: 337, descent_m: 1906, distance_m: 12900, duration_s: 10260 }),
    );

    expect(rail.querySelector('[data-route-rail-name]').textContent).toBe('Mont Fort');
    expect(meta.textContent).toBe('12.9km · 337m ↑ · 1906m ↓');
  });

  it('leaves the time off a recording with none', () => {
    window.pwaRouteRail.open(feature({ ascent_m: 337, descent_m: 1906, distance_m: 12900 }));

    expect(meta.textContent).toBe('12.9km · 337m ↑ · 1906m ↓');
  });

  it('labels its ticks in one unit', () => {
    window.pwaRouteRail.open(feature());

    const labels = Array.from(
      rail.querySelectorAll('[data-route-rail-ticks] span'),
    ).map((span) => span.textContent);
    expect(labels.length).toBeGreaterThan(1);
    expect(new Set(labels.map((label) => label.split(' ')[1])).size).toBe(1);
  });

  it('points the menu at the open route', () => {
    window.pwaRouteRail.open(feature());

    expect(rail.querySelector('[data-route-rail-plan-trip]').getAttribute('href')).toBe(
      `/trips/new/?route=${UUID}`,
    );
    expect(rail.querySelector('[data-route-rename]').getAttribute('data-route-rename')).toBe(
      UUID,
    );
    expect(rail.querySelector('[data-route-rail-actions]').hidden).toBe(false);
  });

  it('cuts a never-sampled route into legs, sizing the cursor from them', () => {
    window.pwaRouteRail.open(feature({ slope: undefined }));

    expect(legPaths()).toHaveLength(2);
    const cursor = window.pwaRouteRail.cursor();
    expect(cursor).not.toBeNull();
    cursor.setIndex(1000);
    expect(cursor.state().index).toBe(23);
  });

  it('cuts a pending share into legs', () => {
    window.pwaRouteRail.open(feature({ uuid: undefined, token: 'abc', pending: true }));

    expect(legPaths()).toHaveLength(2);
  });

  it('hands a pending share’s slope record to the point card', () => {
    // A share carries the same slope record as an owned route.
    const calls = [];
    window.pwaRoutePointCard = {
      attach: (options) => calls.push(options),
      detach: () => {},
    };
    try {
      window.pwaRouteRail.open(feature({ uuid: undefined, token: 'abc', pending: true }));
      expect(calls[0].slope.angles).toHaveLength(24);
    } finally {
      delete window.pwaRoutePointCard;
    }
  });

  it('draws the outline alone for a route with no legs', () => {
    window.pwaRouteRail.open(feature({ slope: undefined, legs: undefined }));

    expect(legPaths()).toHaveLength(0);
    expect(rail.querySelectorAll('[data-route-rail-lane] path')).toHaveLength(1);
    expect(window.pwaRouteRail.cursor()).toBeNull();
  });

  // SNOW-1524: Zoom to route is anyone's, so every route keeps the menu;
  // only the owner items go for a route with no uuid.
  it('keeps the menu for a pending share, with Zoom to route alone', () => {
    window.pwaRouteRail.open(feature({ uuid: undefined, token: 'abc', pending: true }));

    expect(rail.querySelector('[data-route-rail-actions]').hidden).toBe(false);
    expect(visibleMenuItems()).toEqual(['Zoom to route']);
    rail.querySelectorAll('[data-route-rail-owner]').forEach((item) => {
      expect(item.hidden).toBe(true);
    });
  });

  it('keeps Zoom to route alone for an SAC tour not yet saved', () => {
    window.pwaRouteRail.open(feature({ uuid: undefined, tour: true, tour_uuid: 'abc' }));

    expect(rail.querySelector('[data-route-rail-actions]').hidden).toBe(false);
    expect(visibleMenuItems()).toEqual(['Zoom to route']);
  });

  it('shows the owner items again when an owned route replaces a pending share', () => {
    window.pwaRouteRail.open(feature({ uuid: undefined, token: 'abc', pending: true }));
    window.pwaRouteRail.open(feature());

    expect(rail.querySelector('[data-route-rail-actions]').hidden).toBe(false);
    expect(visibleMenuItems()).toHaveLength(5);
  });

  it('offers Zoom to route then the four owner items for an owned route', () => {
    window.pwaRouteRail.open(feature());

    expect(visibleMenuItems()).toEqual([
      'Zoom to route',
      'Plan a trip',
      'Share line',
      'Rename',
      'Delete',
    ]);
  });

  it('seats a pending share\'s Save in the claim slot', () => {
    const save = document.createElement('button');
    save.textContent = 'Save route';

    window.pwaRouteRail.open(
      feature({ uuid: undefined, token: 'abc', pending: true }),
      { claim: save },
    );

    const slot = rail.querySelector('[data-route-rail-claim]');
    expect(slot.hidden).toBe(false);
    expect(slot.contains(save)).toBe(true);
  });

  it('leaves the claim slot empty for an owned route', () => {
    window.pwaRouteRail.open(feature(), { claim: document.createElement('button') });

    const slot = rail.querySelector('[data-route-rail-claim]');
    expect(slot.hidden).toBe(true);
    expect(slot.children).toHaveLength(0);
  });

  it('marks an SAC tour not yet saved for its colours, and nothing else (SNOW-1307)', () => {
    window.pwaRouteRail.open(feature({ uuid: undefined, tour: true, tour_uuid: 'abc' }));
    expect(rail.hasAttribute('data-route-tour')).toBe(true);

    window.pwaRouteRail.open(feature());
    expect(rail.hasAttribute('data-route-tour')).toBe(false);
  });

  it('centres a pending share from the menu too', () => {
    const asked = vi.fn();
    document.addEventListener('snowdesk:route-rail-centre', asked);
    window.pwaRouteRail.open(feature({ uuid: undefined, token: 'abc', pending: true }));

    rail.querySelector('[role="menuitem"][data-route-rail-centre]').click();

    expect(asked).toHaveBeenCalledTimes(1);
    document.removeEventListener('snowdesk:route-rail-centre', asked);
  });

  it('asks the map to centre on the route from the menu, passing the line, and stays open', () => {
    const asked = vi.fn();
    document.addEventListener('snowdesk:route-rail-centre', asked);
    const route = feature();
    window.pwaRouteRail.open(route);

    rail.querySelector('[data-route-rail-centre]').click();

    expect(asked).toHaveBeenCalledTimes(1);
    expect(asked.mock.calls[0][0].detail.coordinates).toBe(route.geometry.coordinates);
    expect(window.pwaRouteRail.isOpen()).toBe(true);
    document.removeEventListener('snowdesk:route-rail-centre', asked);
  });

  it('names the route as the zoom target from Zoom to route (2026-11-27)', () => {
    const asked = vi.fn();
    document.addEventListener('snowdesk:route-rail-centre', asked);
    window.pwaRouteRail.open(feature());
    window.pwaRouteRail.cursor().setIndex(1);

    rail.querySelector('[data-route-rail-centre]').click();

    // A placed point does not change what Zoom to route does.
    expect(asked.mock.calls[0][0].detail.target).toBe('route');
    document.removeEventListener('snowdesk:route-rail-centre', asked);
  });

  it('offers Zoom to point only while a point is placed (2026-11-27)', () => {
    window.pwaRouteRail.open(feature());
    expect(visibleMenuItems()).not.toContain('Zoom to point');

    window.pwaRouteRail.cursor().setIndex(1);
    expect(visibleMenuItems().slice(0, 2)).toEqual(['Zoom to route', 'Zoom to point']);

    window.pwaRouteRail.cursor().setIndex(null);
    expect(visibleMenuItems()).not.toContain('Zoom to point');
  });

  it('asks the map to zoom to the point from Zoom to point', () => {
    const asked = vi.fn();
    document.addEventListener('snowdesk:route-rail-centre', asked);
    const route = feature();
    window.pwaRouteRail.open(route);
    window.pwaRouteRail.cursor().setIndex(1);

    rail.querySelector('[data-route-rail-zoom-point]').click();

    expect(asked).toHaveBeenCalledTimes(1);
    expect(asked.mock.calls[0][0].detail).toEqual({
      coordinates: route.geometry.coordinates, target: 'point',
    });
    document.removeEventListener('snowdesk:route-rail-centre', asked);
  });

  it('ends an SAC tour’s figures with its grade, and no guide time (SNOW-1537)', () => {
    window.pwaRouteRail.open(
      feature({ uuid: undefined, tour: true, tour_uuid: 'abc', sac_time_s: 5400, grade: 'F' }),
    );
    expect(meta.textContent).toBe('0.6km · 200m ↑ · 200m ↓ · F');

    window.pwaRouteRail.open(feature({ sac: { sac_time_s: 12600, grade: 'AD' } }));
    expect(meta.textContent).toBe('0.6km · 200m ↑ · 200m ↓ · AD');

    // A guide time with no seconds is SAC's text, and is left out too.
    window.pwaRouteRail.open(feature({ sac: { sac_time: '2-3 h', grade: '' } }));
    expect(meta.textContent).toBe('0.6km · 200m ↑ · 200m ↓');

    window.pwaRouteRail.open(feature());
    expect(meta.textContent).toBe('0.6km · 200m ↑ · 200m ↓');
  });

  describe('a copy of an SAC tour (SNOW-1303)', () => {
    const sacBlock = () => {
      const node = document.createElement('div');
      node.setAttribute('data-sac-block', '');
      return node;
    };
    beforeEach(() => {
      window.pwaSkiTours = { savedBlock: vi.fn(sacBlock) };
    });
    afterEach(() => {
      delete window.pwaSkiTours;
    });

    it('seats the SAC block for a saved copy', () => {
      window.pwaRouteRail.open(feature({ sac: { grade: 'AD' } }));

      const slot = rail.querySelector('[data-route-rail-claim]');
      expect(slot.hidden).toBe(false);
      expect(slot.querySelector('[data-sac-block]')).not.toBeNull();
      expect(window.pwaSkiTours.savedBlock).toHaveBeenCalledWith({ grade: 'AD' });
    });

    it('ends a saved copy\'s title with the guide pill (SNOW-1354)', () => {
      const pill = document.createElement('a');
      pill.setAttribute('data-route-rail-guide', '');
      window.pwaSkiTours.guidePill = vi.fn(() => pill);
      window.pwaRouteRail.open(feature({ sac: { sac_url: 'https://sac.example/t' } }));

      const title = rail.querySelector('[data-route-rail-title]');
      expect(title.lastElementChild).toBe(pill);
      expect(window.pwaSkiTours.guidePill).toHaveBeenCalledWith({ sac_url: 'https://sac.example/t' });

      // The next route, no SAC copy, takes the pill away.
      window.pwaRouteRail.open(feature());
      expect(title.querySelector('[data-route-rail-guide]')).toBeNull();
    });

    it('gives an SAC tour not yet saved no pill: it keeps the button (SNOW-1354)', () => {
      window.pwaSkiTours.guidePill = vi.fn(() => document.createElement('a'));
      window.pwaRouteRail.open(feature({ uuid: undefined, tour: true, tour_uuid: 'abc' }));

      expect(window.pwaSkiTours.guidePill).not.toHaveBeenCalled();
      expect(rail.querySelector('[data-route-rail-guide]')).toBeNull();
    });

    it('seats the SAC block above a shared copy\'s Save', () => {
      const save = document.createElement('button');
      window.pwaRouteRail.open(
        feature({ uuid: undefined, token: 'abc', pending: true, sac: { grade: 'AD' } }),
        { claim: save },
      );

      const slot = rail.querySelector('[data-route-rail-claim]');
      expect(slot.children).toHaveLength(2);
      expect(slot.children[0].hasAttribute('data-sac-block')).toBe(true);
      expect(slot.children[1]).toBe(save);
    });
  });

  it('omits an unknown ascent rather than showing zero', () => {
    window.pwaRouteRail.open(feature({ ascent_m: null }));

    expect(meta.textContent).toBe('0.6km · 200m ↓');
  });

  it('drops the steep-terrain figure (SNOW-1065)', () => {
    window.pwaRouteRail.open(feature({ terrain: { surveyed_m: 620, steep_m: 300 } }));

    expect(meta.textContent).not.toMatch(/steep/);
  });
});

describe('tapping the profile (2026-10-02)', () => {
  const index = () => window.pwaRouteRail.cursor().state().index;

  it('places the point under a tap on the top line', () => {
    window.pwaRouteRail.open(feature());
    layOutLane();

    // 500 of 1000 is sample 12 of 24; the top of the track is 5 px down.
    onLane('click', 500, 5);

    expect(index()).toBe(12);
  });

  it('takes a tap loosely either side of the line, and on a leg fill', () => {
    window.pwaRouteRail.open(feature());
    layOutLane();

    onLane('click', 500, 22);
    expect(index()).toBe(12);

    // The left end's outline is 75 px down; the fill under it is a leg's.
    onLane('click', 20, 62, legPaths()[0]);
    expect(index()).toBe(0);
  });

  it('places nothing for a tap down in the fill, away from the line', () => {
    window.pwaRouteRail.open(feature());
    layOutLane();

    onLane('click', 500, 70, legPaths()[1]);

    expect(index()).toBeNull();
  });

  it('moves a placed point to the next tap on the line', () => {
    window.pwaRouteRail.open(feature());
    layOutLane();
    onLane('click', 500, 5);

    onLane('click', 20, 75);

    expect(index()).toBe(0);
  });

  it('places nothing on a hover', () => {
    window.pwaRouteRail.open(feature());
    layOutLane();

    onLane('pointermove', 500, 5);
    onLane('mousemove', 500, 5);

    expect(index()).toBeNull();
  });

  it('shows a mouse the pointer over the line and a sideways arrow in the fill', () => {
    window.pwaRouteRail.open(feature());
    layOutLane();

    onLane('mousemove', 500, 5);
    expect(lane.style.cursor).toBe('pointer');

    onLane('mousemove', 500, 70);
    expect(lane.style.cursor).toBe('ew-resize');
  });
});

describe('scrubbing the profile (2026-10-19)', () => {
  const index = () => window.pwaRouteRail.cursor().state().index;

  it('moves the point with the finger, from a press down in the fill', () => {
    window.pwaRouteRail.open(feature());
    layOutLane();

    onLane('pointerdown', 100, 70, legPaths()[0], 'touch');
    onLane('pointermove', 300, 70, lane, 'touch');
    expect(index()).toBe(7);

    // Any height: the finger has drifted up off the profile entirely.
    onLane('pointermove', 600, -30, lane, 'touch');
    expect(index()).toBe(14);

    onLane('pointerup', 600, -30, lane, 'touch');
    expect(index()).toBe(14);
  });

  it('scrubs with a mouse too, clamped to the route', () => {
    window.pwaRouteRail.open(feature());
    layOutLane();

    onLane('pointerdown', 500, 5);
    onLane('pointermove', 1200, 5);
    onLane('pointerup', 1200, 5);

    expect(index()).toBe(23);
  });

  it('leaves a press that never moves DRAG_PX sideways to the click', () => {
    window.pwaRouteRail.open(feature());
    layOutLane();

    onLane('pointerdown', 500, 70, lane, 'touch');
    onLane('pointermove', 504, 40, lane, 'touch');
    onLane('pointerup', 504, 40, lane, 'touch');

    expect(index()).toBeNull();
  });

  it('swallows the click a scrub ends with', () => {
    window.pwaRouteRail.open(feature());
    layOutLane();

    onLane('pointerdown', 100, 5);
    onLane('pointermove', 600, 70);
    onLane('pointerup', 600, 70);
    onLane('click', 20, 75);
    expect(index()).toBe(14);

    // The next click is a real tap again.
    onLane('click', 20, 75);
    expect(index()).toBe(0);
  });

  it('stops following the pointer once it lifts', () => {
    window.pwaRouteRail.open(feature());
    layOutLane();

    onLane('pointerdown', 100, 70, lane, 'touch');
    onLane('pointermove', 600, 70, lane, 'touch');
    onLane('pointerup', 600, 70, lane, 'touch');
    onLane('pointermove', 900, 70, lane, 'touch');

    expect(index()).toBe(14);
  });

  it('keeps scrubbing when the leg a finger landed on loses its capture', () => {
    window.pwaRouteRail.open(feature());
    layOutLane();

    onLane('pointerdown', 100, 70, legPaths()[0], 'touch');
    onLane('pointermove', 300, 70, lane, 'touch');
    // Taking the capture for the lane ends the path's implicit one, and
    // that event bubbles to the lane.
    onLane('lostpointercapture', 300, 70, legPaths()[0], 'touch');
    onLane('pointermove', 600, 70, lane, 'touch');

    expect(index()).toBe(14);
  });

  it('holds the page still while a finger scrubs, and only then', () => {
    window.pwaRouteRail.open(feature());
    layOutLane();
    const touchmove = () => {
      const event = new Event('touchmove', { bubbles: true, cancelable: true });
      lane.dispatchEvent(event);
      return event.defaultPrevented;
    };

    onLane('pointerdown', 100, 70, lane, 'touch');
    expect(touchmove()).toBe(false);

    onLane('pointermove', 300, 70, lane, 'touch');
    expect(touchmove()).toBe(true);

    onLane('pointerup', 300, 70, lane, 'touch');
    expect(touchmove()).toBe(false);
  });

  it('ignores a second finger landing mid-scrub', () => {
    window.pwaRouteRail.open(feature());
    layOutLane();

    onLane('pointerdown', 100, 70, lane, 'touch');
    onLane('pointermove', 300, 70, lane, 'touch');
    const second = new MouseEvent('pointerdown', { bubbles: true, clientX: 900, clientY: 70 });
    Object.defineProperty(second, 'pointerId', { value: 8 });
    Object.defineProperty(second, 'isPrimary', { value: false });
    lane.dispatchEvent(second);
    onLane('pointermove', 600, 70, lane, 'touch');
    onLane('pointerup', 600, 70, lane, 'touch');

    expect(index()).toBe(14);
  });

  it('starts nothing on a right-button drag', () => {
    window.pwaRouteRail.open(feature());
    layOutLane();

    const down = new MouseEvent('pointerdown', { bubbles: true, clientX: 100, clientY: 70, button: 2 });
    Object.defineProperty(down, 'pointerId', { value: 7 });
    lane.dispatchEvent(down);
    onLane('pointermove', 600, 70);

    expect(index()).toBeNull();
  });

  it('stops on a cancelled pointer, as when the page takes a vertical pan', () => {
    window.pwaRouteRail.open(feature());
    layOutLane();

    onLane('pointerdown', 100, 70, lane, 'touch');
    onLane('pointercancel', 100, 70, lane, 'touch');
    onLane('pointermove', 600, 70, lane, 'touch');

    expect(index()).toBeNull();
  });
});

describe('the cursor line (SNOW-1019)', () => {
  /** @returns {?Element} The cursor line, if drawn. */
  const cursorLine = () => rail.querySelector('[data-route-rail-cursor]');

  it('draws the cursor index by share, and hides on null', () => {
    window.pwaRouteRail.open(feature());
    expect(cursorLine()).toBeNull();

    window.pwaRouteRail.cursor().setIndex(5);
    // Sample 5 of 24: the middle of the sixth share of 1000.
    expect(Number(cursorLine().getAttribute('x1'))).toBeCloseTo((5.5 / 24) * 1000);
    expect(cursorLine().getAttribute('pointer-events')).toBe('none');
    expect(cursorLine().getAttribute('vector-effect')).toBe('non-scaling-stroke');

    window.pwaRouteRail.cursor().setIndex(null);
    expect(cursorLine()).toBeNull();
  });

  it('reports the panel’s bottom edge below its cursor, for the leader line', () => {
    window.pwaRouteRail.open(feature());
    vi.spyOn(rail.querySelector('[data-route-rail-lane]'), 'getBoundingClientRect')
      .mockReturnValue({ left: 10, top: 100, right: 1010, bottom: 196, width: 1000, height: 96 });
    vi.spyOn(rail, 'getBoundingClientRect')
      .mockReturnValue({ left: 0, top: 40, right: 1020, bottom: 210, width: 1020, height: 170 });
    expect(window.pwaRouteRail.cursorPoint()).toBeNull();

    window.pwaRouteRail.cursor().setIndex(5);
    const point = window.pwaRouteRail.cursorPoint();

    expect(point.x).toBeCloseTo(10 + (5.5 / 24) * 1000);
    expect(point.y).toBe(210);
  });

  it('announces opening and closing, which the leader line follows', () => {
    const heard = vi.fn();
    document.addEventListener('snowdesk:route-rail-changed', heard);

    window.pwaRouteRail.open(feature());
    window.pwaRouteRail.close();

    expect(heard).toHaveBeenCalledTimes(2);
    document.removeEventListener('snowdesk:route-rail-changed', heard);
  });

  it('clears the cursor when the rail closes', () => {
    window.pwaRouteRail.open(feature());
    const cursor = window.pwaRouteRail.cursor();
    cursor.setIndex(3);

    window.pwaRouteRail.close();

    expect(cursor.state()).toEqual({ index: null });
  });
});

describe('the point\'s readout (2026-10-02)', () => {
  it('puts a dot on the outline, the elevation above and the distance below', () => {
    window.pwaRouteRail.open(feature());
    expect(readout.hidden).toBe(true);

    window.pwaRouteRail.cursor().setIndex(11);

    expect(readout.hidden).toBe(false);
    // Sample 11 of 24 sits at 11.5 / 24 of the track: just short of the
    // top, at 1500 + 38.3 × 5 m.
    expect(elevationLabel.textContent).toBe('1692 m');
    expect(distanceLabel.textContent).toBe('300 m');
    expect(dot.hidden).toBe(false);
    expect(parseFloat(dot.style.left)).toBeCloseTo((11.5 / 24) * 100, 2);
    expect(parseFloat(dot.style.top)).toBeLessThan(10);
  });

  it('sits right of the line while the figures fit', () => {
    window.pwaRouteRail.open(feature());
    layOutLane();
    vi.spyOn(elevationLabel, 'getBoundingClientRect').mockReturnValue({ width: 60 });

    window.pwaRouteRail.cursor().setIndex(11);

    expect(readout.getAttribute('data-side')).toBe('right');
    expect(elevationLabel.style.left).toBe('calc(47.917% + 9px)');
    expect(elevationLabel.style.right).toBe('');
    expect(distanceLabel.style.left).toBe('calc(47.917% + 9px)');
  });

  it('moves left of the line near the end, where they would not fit', () => {
    window.pwaRouteRail.open(feature());
    layOutLane();
    vi.spyOn(elevationLabel, 'getBoundingClientRect').mockReturnValue({ width: 60 });

    window.pwaRouteRail.cursor().setIndex(23);

    expect(readout.getAttribute('data-side')).toBe('left');
    expect(elevationLabel.style.right).toBe('calc(2.083% + 9px)');
    expect(elevationLabel.style.left).toBe('');
  });

  it('keeps the distance but drops the dot and height with no elevation', () => {
    const flat = feature();
    flat.geometry.coordinates = flat.geometry.coordinates.map(([lon, lat]) => [lon, lat]);
    window.pwaRouteRail.open(flat);

    window.pwaRouteRail.cursor().setIndex(11);

    expect(distanceLabel.textContent).toBe('300 m');
    expect(elevationLabel.hidden).toBe(true);
    expect(dot.hidden).toBe(true);
  });

  it('hides when the point clears', () => {
    window.pwaRouteRail.open(feature());
    window.pwaRouteRail.cursor().setIndex(11);

    window.pwaRouteRail.cursor().setIndex(null);

    expect(readout.hidden).toBe(true);
  });
});

describe('the panel resizing (SNOW-1019)', () => {
  it('announces a change in the panel\'s height, and moves nothing', () => {
    window.pwaRouteRail.open(feature());
    const heard = vi.fn();
    document.addEventListener('snowdesk:route-rail-resized', heard);

    for (const { target, callback } of observed) {
      if (target === rail) callback([]);
    }

    expect(heard).toHaveBeenCalledTimes(1);
    // SNOW-1068: pinned top-left, the panel lifts nothing at the foot.
    expect(mapEl.style.getPropertyValue('--route-rail-height')).toBe('');
    document.removeEventListener('snowdesk:route-rail-resized', heard);
  });

  it('observes the rail itself', () => {
    expect(observed.some(({ target }) => target === rail)).toBe(true);
  });
});

describe('the point header (SNOW-1068)', () => {
  const eyebrow = () => document.getElementById('route-rail-eyebrow');
  const title = () => rail.querySelector('[data-route-rail-title]');
  const meta = () => rail.querySelector('[data-route-rail-meta]');
  const closeButton = () => rail.querySelector('[data-route-rail-close]');

  it('names a part of a recording in the eyebrow (SNOW-1743)', () => {
    window.pwaRouteRail.open(feature({ source: 'REC_PART', provenance: { kind: 'part' } }));
    expect(eyebrow().textContent).toBe('Route · Part of a recording');
  });

  it('shows the route header with no point placed', () => {
    window.pwaRouteRail.open(feature());
    expect(eyebrow().textContent).toBe('Route');
    expect(title().hidden).toBe(false);
    expect(meta().hidden).toBe(false);
    expect(rail.hasAttribute('data-route-rail-point')).toBe(false);
    expect(closeButton().getAttribute('aria-label')).toBe('Close the route profile');
  });

  it('keeps the route header when a point is placed (2026-10-18)', () => {
    window.pwaRouteRail.open(feature());
    window.pwaRouteRail.cursor().setIndex(5);
    expect(rail.hasAttribute('data-route-rail-point')).toBe(true);
    // The point header sits under the profile now, not in the title's place.
    expect(title().hidden).toBe(false);
    expect(meta().hidden).toBe(false);
    expect(eyebrow().textContent).toBe('Route');
    expect(closeButton().getAttribute('aria-label')).toBe('Close the route profile');
  });

  it('closes the route on the ×, even with a point placed', () => {
    window.pwaRouteRail.open(feature());
    const cursor = window.pwaRouteRail.cursor();
    cursor.setIndex(5);

    closeButton().click();

    expect(cursor.state().index).toBeNull();
    expect(window.pwaRouteRail.isOpen()).toBe(false);
  });

  it('restores the route header when the panel closes on a point', () => {
    window.pwaRouteRail.open(feature());
    window.pwaRouteRail.cursor().setIndex(5);
    window.pwaRouteRail.close();
    expect(eyebrow().textContent).toBe('Route');
    expect(title().hidden).toBe(false);
  });
});

describe('lifetime', () => {
  it('stays open while a sheet opens and closes over it', async () => {
    window.pwaRouteRail.open(feature());

    sheet.removeAttribute('hidden');
    await Promise.resolve();
    expect(rail.hidden).toBe(false);

    sheet.setAttribute('hidden', '');
    await Promise.resolve();
    expect(rail.hidden).toBe(false);
    expect(window.pwaRouteRail.cursor()).not.toBeNull();
  });

  it('closes on its own ×', () => {
    window.pwaRouteRail.open(feature());

    rail.querySelector('[data-route-rail-close]').click();

    expect(rail.hidden).toBe(true);
    expect(mapEl.hasAttribute('data-route-rail-open')).toBe(false);
    expect(window.pwaRouteRail.cursor()).toBeNull();
  });

  it('clears the point before it lets the cursor go', () => {
    // The map follows the cursor to draw its dot, and never sees the
    // rail's own ×, Escape or backdrop closes. So close() has to say
    // `index: null` to whoever is still listening.
    window.pwaRouteRail.open(feature());
    const cursor = window.pwaRouteRail.cursor();
    const heard = [];
    cursor.subscribe((state) => heard.push(state.index));
    cursor.setIndex(5);

    window.pwaRouteRail.close();

    expect(heard).toEqual([5, null]);
  });

  it('closes on Escape when nothing else is open', () => {
    window.pwaRouteRail.open(feature());

    pressEscape();

    expect(rail.hidden).toBe(true);
  });

  it('clears a placed point on the first Escape and closes on the next (SNOW-1064)', () => {
    window.pwaRouteRail.open(feature());
    const cursor = window.pwaRouteRail.cursor();
    cursor.setIndex(5);

    pressEscape();

    expect(cursor.state().index).toBeNull();
    expect(rail.hidden).toBe(false);

    pressEscape();

    expect(rail.hidden).toBe(true);
  });

  it('attaches the point card on open and detaches it on close (SNOW-1064)', () => {
    const calls = [];
    window.pwaRoutePointCard = {
      attach: (options) => calls.push(['attach', options]),
      detach: () => calls.push(['detach']),
    };
    try {
      window.pwaRouteRail.open(feature());
      const attached = calls.find((call) => call[0] === 'attach');
      expect(attached[1].cursor).toBe(window.pwaRouteRail.cursor());
      expect(attached[1].sampleCount).toBe(24);
      calls.length = 0;
      window.pwaRouteRail.close();
      expect(calls).toEqual([['detach']]);
    } finally {
      delete window.pwaRoutePointCard;
    }
  });

  it('leaves Escape to an open sheet', () => {
    window.pwaRouteRail.open(feature());
    sheet.removeAttribute('hidden');

    pressEscape();

    expect(rail.hidden).toBe(false);
  });

  it('leaves Escape to a field being edited', () => {
    window.pwaRouteRail.open(feature());
    const input = rail.querySelector('[data-row-rename-input]');

    pressEscape(input);

    expect(rail.hidden).toBe(false);
  });

  describe('a registered flyout takes the Escape (SNOW-1335)', () => {
    const FLYOUTS = [
      'basemap-menu',
      'map-zoom-flyout',
      'map-calendar',
      'alerts',
      'map-help-menu',
      'map-legend-card',
    ];
    let open = [];

    beforeEach(() => {
      open = [];
      window.pwaMapOverlays = { openNames: () => open.slice() };
    });

    afterEach(() => {
      delete window.pwaMapOverlays;
    });

    it.each(FLYOUTS)('leaves the route open while %s is open', (name) => {
      window.pwaRouteRail.open(feature());
      open = [name];

      pressEscape();

      expect(rail.hidden).toBe(false);
    });

    it.each(FLYOUTS)('leaves the point placed while %s is open', (name) => {
      window.pwaRouteRail.open(feature());
      const cursor = window.pwaRouteRail.cursor();
      cursor.setIndex(5);
      open = [name];

      pressEscape();

      expect(cursor.state().index).toBe(5);
      expect(rail.hidden).toBe(false);
    });

    it('clears the point, then closes, when nothing registered is open', () => {
      window.pwaRouteRail.open(feature());
      const cursor = window.pwaRouteRail.cursor();
      cursor.setIndex(5);

      pressEscape();
      expect(cursor.state().index).toBeNull();

      pressEscape();
      expect(rail.hidden).toBe(true);
    });
  });

  it('replaces its contents when another route opens', () => {
    window.pwaRouteRail.open(feature());
    window.pwaRouteRail.open(feature({ name: 'Rosablanche' }));

    expect(rail.querySelector('[data-route-rail-name]').textContent).toBe('Rosablanche');
    expect(rail.hidden).toBe(false);
  });
});

describe('Delete', () => {
  it('posts nothing when the confirmation is declined', () => {
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    vi.spyOn(window, 'confirm').mockReturnValue(false);
    window.pwaRouteRail.open(feature());

    rail.querySelector('[data-route-rail-delete]').click();

    expect(window.confirm).toHaveBeenCalledWith(
      "Delete Mont Fort? You'll need the .gpx file again to put it back.",
    );
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('posts, closes and announces once confirmed', async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, status: 200 });
    vi.stubGlobal('fetch', fetchMock);
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    const changed = vi.fn();
    document.addEventListener('snowdesk:routes-changed', changed);
    window.pwaRouteRail.open(feature());

    rail.querySelector('[data-route-rail-delete]').click();
    await vi.waitFor(() => expect(changed).toHaveBeenCalled());

    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe(`/routes/partials/${UUID}/delete/`);
    expect(init.method).toBe('POST');
    expect(init.headers['X-CSRFToken']).toBe('tok');
    expect(rail.hidden).toBe(true);
    document.removeEventListener('snowdesk:routes-changed', changed);
  });
});

describe('a route kept on a guest\'s device (SNOW-1761)', () => {
  const guests = (extra) => feature({ on_device: true, ...extra });

  beforeEach(() => {
    rail.dataset.signinUrl = '/sign-in/';
    window.pwaSavedRoutes = {
      request: vi.fn(async () => new Response(null, { status: 200 })),
      terrain: vi.fn(async () => []),
    };
  });

  afterEach(() => {
    delete rail.dataset.signinUrl;
    delete window.pwaSavedRoutes;
  });

  it('offers what a guest has, planning by way of sign-in', () => {
    window.pwaRouteRail.open(guests());

    expect(visibleMenuItems()).toEqual(['Zoom to route', 'Plan a trip', 'Share line', 'Rename', 'Delete']);
    expect(rail.querySelector('[data-route-rail-plan-trip]').getAttribute('href')).toMatch(/^\/sign-in\/\?next=/);
    expect(rail.querySelector('[data-route-rename]').getAttribute('data-route-rename')).toBe(UUID);
  });

  it('puts an account\'s menu back for the next route', () => {
    window.pwaRouteRail.open(feature({ line_shared: true }));
    const before = visibleMenuItems();
    window.pwaRouteRail.open(guests());
    window.pwaRouteRail.open(feature({ line_shared: true }));

    expect(visibleMenuItems()).toEqual(before);
    expect(rail.querySelector('[data-route-rail-plan-trip]').getAttribute('href')).toContain('/trips/new/');
  });

  it('is deleted on the device, once told it cannot be undone', async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    window.pwaRouteRail.open(guests());

    rail.querySelector('[data-route-rail-delete]').click();
    await vi.waitFor(() => expect(rail.hidden).toBe(true));

    expect(window.confirm).toHaveBeenCalledWith(
      "Delete Mont Fort? It is saved on this device only, so this can't be undone.",
    );
    expect(window.pwaSavedRoutes.request.mock.calls[0][0]).toBe(`/routes/partials/${UUID}/delete/`);
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

describe('Share line (SNOW-1733)', () => {
  const LINK = 'https://snowdesk.info/l/tok/';

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("asks for the route's link and shares it titled with its name", async () => {
    const createShare = vi.fn(() => Promise.resolve(LINK));
    const shareOrCopy = vi.fn(() => Promise.resolve('shared'));
    vi.stubGlobal('pwaShare', { createShare, shareOrCopy });
    window.pwaRouteRail.open(feature({ name: 'Haute Route' }));

    rail.querySelector('[data-route-rail-share]').click();
    await vi.waitFor(() => expect(shareOrCopy).toHaveBeenCalled());

    expect(createShare).toHaveBeenCalledWith(`/l/route/${UUID}/share/`, 'tok');
    expect(shareOrCopy).toHaveBeenCalledWith(LINK, 'Haute Route');
  });

  it('offers Stop sharing only while the link is live, and after a share', async () => {
    vi.stubGlobal('pwaShare', {
      createShare: vi.fn(() => Promise.resolve(LINK)),
      shareOrCopy: vi.fn(() => Promise.resolve('shared')),
    });
    window.pwaRouteRail.open(feature());
    expect(visibleMenuItems()).not.toContain('Stop sharing');
    expect(visibleMenuItems()).not.toContain('Share trip');

    rail.querySelector('[data-route-rail-share]').click();

    await vi.waitFor(() => expect(visibleMenuItems()).toContain('Stop sharing'));
  });

  it('Stop sharing posts to the route\'s stop URL and hides itself', async () => {
    globalThis.fetch = vi.fn(() => Promise.resolve({ ok: true, json: () => Promise.resolve({}) }));
    window.pwaRouteRail.open(feature({ line_shared: true }));
    expect(visibleMenuItems()).toContain('Stop sharing');

    rail.querySelector('[data-route-rail-stop]').click();

    await vi.waitFor(() => expect(visibleMenuItems()).not.toContain('Stop sharing'));
    expect(globalThis.fetch).toHaveBeenCalledWith(
      `/l/route/${UUID}/stop/`,
      expect.objectContaining({ method: 'POST' }),
    );
  });

  it('hides Share line on a recording, and keeps Stop sharing while live (SNOW-1743)', () => {
    window.pwaRouteRail.open(feature({ line_recorded: true, line_shared: true }));
    expect(visibleMenuItems()).not.toContain('Share line');
    expect(visibleMenuItems()).toContain('Stop sharing');

    window.pwaRouteRail.open(feature({ line_recorded: true }));
    expect(visibleMenuItems()).not.toContain('Share line');
    expect(visibleMenuItems()).not.toContain('Stop sharing');

    window.pwaRouteRail.open(feature());
    expect(visibleMenuItems()).toContain('Share line');
  });

  it('keeps Stop sharing when the stop fails', async () => {
    globalThis.fetch = vi.fn(() => Promise.resolve({ ok: false, status: 503 }));
    window.pwaRouteRail.open(feature({ line_shared: true }));

    rail.querySelector('[data-route-rail-stop]').click();
    await Promise.resolve();
    await Promise.resolve();

    expect(visibleMenuItems()).toContain('Stop sharing');
  });
});

describe('a line opened from its own link (SNOW-1733)', () => {
  /**
   * The Feature lines:geojson answers: a token, no uuid.
   *
   * @param {object} [overrides]
   * @returns {object}
   */
  function linked(overrides) {
    return feature({
      uuid: undefined,
      line_token: 'tok123',
      name: 'Pigne',
      trip_label: 'Trip · Sun 20 Dec',
      urls: { terrain: '/l/tok123/terrain.json' },
      save_url: '/l/partials/tok123/save/',
      ...overrides,
    });
  }

  it('offers none of its owner\'s actions', () => {
    window.pwaRouteRail.open(linked());

    expect(visibleMenuItems()).toEqual(['Zoom to route']);
  });

  it('seats Save a copy in the claim slot', () => {
    const save = document.createElement('button');
    save.textContent = 'Save a copy';
    window.pwaRouteRail.open(linked(), { claim: save });

    const claim = rail.querySelector('[data-route-rail-claim]');
    expect(claim.hidden).toBe(false);
    expect(claim.textContent).toBe('Save a copy');
  });
});

describe('a tour (SNOW-1562)', () => {
  const TOUR = 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee';
  const ORGANISER_URLS = {
    terrain: `/trips/${TOUR}/terrain.json`,
    gpx: `/trips/${TOUR}/tour.gpx`,
    plan: `/trips/new/?trip=${TOUR}`,
    share: `/trips/${TOUR}/share/`,
    edit: `/trips/${TOUR}/edit-route/`,
    restore: `/trips/${TOUR}/restore-route/`,
  };

  /**
   * A tour's route Feature: no uuid, its kind line and its URLs.
   *
   * @param {object} urls What the feature's `urls` carries.
   * @returns {object}
   */
  function tour(urls) {
    return feature({
      uuid: undefined,
      kind: 'route',
      trip_kind: 'tour',
      trip_label: 'Trip · Fri 13 Mar',
      urls,
    });
  }

  it('names its day in the eyebrow (SNOW-1568: "Trip ·")', () => {
    window.pwaRouteRail.open(tour(ORGANISER_URLS));

    expect(document.getElementById('route-rail-eyebrow').textContent).toBe('Trip · Fri 13 Mar');
  });

  it('names a plan\'s day in the eyebrow, not "Route"', () => {
    window.pwaRouteRail.open(feature({ uuid: undefined, kind: 'route', trip_label: 'Trip · Sat 14 Mar' }));

    expect(document.getElementById('route-rail-eyebrow').textContent).toBe('Trip · Sat 14 Mar');
  });

  it('offers the organiser Plan a trip and Share trip, and no Rename or Delete', () => {
    window.pwaRouteRail.open(tour(ORGANISER_URLS));

    // No `line_share_url` on this feature, so no Share line.
    expect(visibleMenuItems()).toEqual(['Zoom to route', 'Plan a trip', 'Share trip']);
    expect(rail.querySelector('[data-route-rail-plan-trip]').getAttribute('href')).toBe(
      ORGANISER_URLS.plan,
    );
  });

  it('offers a participant Plan a trip alone', () => {
    const { terrain, gpx, plan } = ORGANISER_URLS;
    window.pwaRouteRail.open(tour({ terrain, gpx, plan }));

    expect(visibleMenuItems()).toEqual(['Zoom to route', 'Plan a trip']);
  });

  it('offers a participant Share line, and Stop sharing while it is live', () => {
    const { terrain, gpx, plan } = ORGANISER_URLS;
    window.pwaRouteRail.open(feature({
      uuid: undefined,
      trip_kind: 'tour',
      trip_uuid: TOUR,
      urls: { terrain, gpx, plan },
      line_share_url: `/l/trip/${TOUR}/share/`,
      line_stop_url: `/l/trip/${TOUR}/stop/`,
      line_shared: true,
    }));

    expect(visibleMenuItems()).toEqual([
      'Zoom to route', 'Plan a trip', 'Share line', 'Stop sharing',
    ]);
  });

  it('offers a recorded day no Share line, and Stop sharing while live (SNOW-1743)', () => {
    const { terrain, gpx, plan } = ORGANISER_URLS;
    window.pwaRouteRail.open(feature({
      uuid: undefined,
      trip_kind: 'tour',
      trip_uuid: TOUR,
      urls: { terrain, gpx, plan },
      line_share_url: `/l/trip/${TOUR}/share/`,
      line_stop_url: `/l/trip/${TOUR}/stop/`,
      line_shared: true,
      line_recorded: true,
    }));

    expect(visibleMenuItems()).toEqual(['Zoom to route', 'Plan a trip', 'Stop sharing']);
  });

  it("offers Share line on a participant's plan, which has no URLs", () => {
    window.pwaRouteRail.open(feature({
      uuid: undefined,
      trip_uuid: TOUR,
      line_share_url: `/l/trip/${TOUR}/share/`,
      line_stop_url: `/l/trip/${TOUR}/stop/`,
    }));

    expect(visibleMenuItems()).toEqual(['Zoom to route', 'Share line']);
  });

  it('reads the URLs when MapLibre hands them back JSON-encoded', () => {
    window.pwaRouteRail.open(tour(JSON.stringify(ORGANISER_URLS)));

    expect(visibleMenuItems()).toEqual(['Zoom to route', 'Plan a trip', 'Share trip']);
  });

  it("Share line asks for the trip's line link, Share trip for the trip's", async () => {
    const createShare = vi.fn(() => Promise.resolve('https://snowdesk.info/l/tok/'));
    const shareOrCopy = vi.fn(() => Promise.resolve('shared'));
    vi.stubGlobal('pwaShare', { createShare, shareOrCopy });
    window.pwaRouteRail.open(feature({
      uuid: undefined,
      name: 'Pigne',
      trip_kind: 'tour',
      trip_uuid: TOUR,
      urls: ORGANISER_URLS,
      line_share_url: `/l/trip/${TOUR}/share/`,
    }));

    rail.querySelector('[data-route-rail-share]').click();
    await vi.waitFor(() => expect(shareOrCopy).toHaveBeenCalled());
    expect(createShare).toHaveBeenCalledWith(`/l/trip/${TOUR}/share/`, 'tok');
    expect(shareOrCopy).toHaveBeenCalledWith('https://snowdesk.info/l/tok/', 'Pigne');

    rail.querySelector('[data-route-rail-share-trip]').click();
    await vi.waitFor(() => expect(createShare).toHaveBeenCalledTimes(2));
    expect(createShare).toHaveBeenLastCalledWith(ORGANISER_URLS.share, 'tok');
  });

  it('gives a route opened after it its own menu back', () => {
    window.pwaRouteRail.open(tour({ plan: ORGANISER_URLS.plan }));
    window.pwaRouteRail.open(feature());

    expect(visibleMenuItems()).toEqual([
      'Zoom to route',
      'Plan a trip',
      'Share line',
      'Rename',
      'Delete',
    ]);
    expect(rail.querySelector('[data-route-rail-plan-trip]').getAttribute('href')).toBe(
      `/trips/new/?route=${UUID}`,
    );
  });
});

describe('Open the trip (Hugo, 2026-11-25)', () => {
  const PAGE = '/trips/99999999-8888-7777-6666-555555555555/';

  it("follows Zoom to route on a plan's panel, linking to its page", () => {
    window.pwaRouteRail.open(feature({ uuid: undefined, page_url: PAGE }));

    expect(visibleMenuItems()).toEqual(['Zoom to route', 'Open the trip']);
    expect(rail.querySelector('[data-route-rail-trip-page]').getAttribute('href')).toBe(PAGE);
  });

  it("keeps a tour's actions in their order after it", () => {
    window.pwaRouteRail.open(feature({
      uuid: undefined,
      page_url: PAGE,
      trip_kind: 'tour',
      urls: { plan: '/trips/new/?trip=x', share: '/trips/x/share/' },
    }));

    expect(visibleMenuItems()).toEqual(['Zoom to route', 'Open the trip', 'Plan a trip', 'Share trip']);
  });

  it('is gone for a route, which has no page', () => {
    window.pwaRouteRail.open(feature({ uuid: undefined, page_url: PAGE }));
    window.pwaRouteRail.open(feature());

    expect(visibleMenuItems()).not.toContain('Open the trip');
  });
});

describe('Trip notes (SNOW-1563)', () => {
  const TRIP = '99999999-8888-7777-6666-555555555555';
  const NOTES = `/trips/partials/${TRIP}/notes/`;
  const UPLOAD = `/trips/partials/${TRIP}/upload/`;
  const notesEl = () => rail.querySelector('[data-route-rail-trip-notes]');
  const addEl = () => rail.querySelector('[data-route-rail-trip-notes-add]');
  const editEl = () => rail.querySelector('[data-route-rail-trip-notes-edit]');
  const tourEl = () => rail.querySelector('[data-route-rail-tour-notes]');

  /**
   * A trip's feature: a plan's, or a tour's with `trip_kind`.
   *
   * @param {object} props
   * @returns {object}
   */
  function trip(props) {
    return feature({ uuid: undefined, ...props });
  }

  afterEach(() => {
    delete window.pwaTripNotes;
    delete window.pwaRowFocus;
  });

  it("shows a plan's Add trip notes when its feature carries the URL", () => {
    window.pwaRouteRail.open(trip({ urls: { notes: NOTES, upload: UPLOAD } }));

    expect(notesEl().hidden).toBe(false);
    expect(addEl().hidden).toBe(false);
    expect(editEl().hidden).toBe(true);
    expect(tourEl().hidden).toBe(true);
  });

  it('shows nothing for a link-holder\'s plan, nor for a route', () => {
    window.pwaRouteRail.open(trip({}));
    expect(notesEl().hidden).toBe(true);

    window.pwaRouteRail.open(feature());
    expect(notesEl().hidden).toBe(true);
  });

  it('opens the Trip notes sheet on the trip', () => {
    const open = vi.fn();
    window.pwaTripNotes = { open };
    window.pwaRouteRail.open(trip({ urls: JSON.stringify({ notes: NOTES, upload: UPLOAD }) }));

    addEl().querySelector('button').click();

    expect(open).toHaveBeenCalledWith(NOTES, TRIP);
  });

  it("lists a tour's notes and each observation, with Edit trip notes", () => {
    window.pwaRouteRail.open(trip({
      trip_kind: 'tour',
      notes: 'Deep and cold',
      observations: [
        { label: 'Fresh wind slab · 3,050 m', latitude: 46.1, longitude: 7.4 },
        { label: 'Whumpfing', latitude: 46.2, longitude: 7.5 },
      ],
      urls: { notes: NOTES, upload: UPLOAD },
    }));

    expect(tourEl().hidden).toBe(false);
    expect(rail.querySelector('[data-route-rail-tour-notes-text]').textContent).toBe('Deep and cold');
    const labels = [...rail.querySelectorAll('[data-trip-observation-label]')].map(
      (el) => el.textContent,
    );
    expect(labels).toEqual(['Fresh wind slab · 3,050 m', 'Whumpfing']);
    expect(editEl().hidden).toBe(false);
    expect(addEl().hidden).toBe(true);
  });

  it("shows a participant the tour's list, with no Edit trip notes", () => {
    window.pwaRouteRail.open(trip({
      trip_kind: 'tour',
      notes: '',
      observations: [{ label: 'Whumpfing', latitude: 46.2, longitude: 7.5 }],
      urls: { plan: '/trips/new/' },
    }));

    expect(tourEl().hidden).toBe(false);
    expect(rail.querySelector('[data-route-rail-tour-notes-text]').hidden).toBe(true);
    expect(editEl().hidden).toBe(true);
  });

  it('focuses the map on an observation row', () => {
    const reveal = vi.fn();
    window.pwaRowFocus = { reveal };
    window.pwaRouteRail.open(trip({
      trip_kind: 'tour',
      observations: [{ label: 'Whumpfing', latitude: 46.2, longitude: 7.5 }],
    }));

    rail.querySelector('[data-trip-observation]').click();

    expect(reveal).toHaveBeenCalledTimes(1);
    expect(reveal.mock.calls[0][0].coordinates).toEqual([7.5, 46.2]);
  });
});

describe('Add observation on the trip panel (Hugo, 2026-11-26)', () => {
  const TRIP = '99999999-8888-7777-6666-555555555555';
  const NOTES = `/trips/partials/${TRIP}/notes/`;
  const BOUNDS = [7.4, 46.1, 7.41, 46.11];
  const observeEl = () => rail.querySelector('[data-route-rail-trip-observe]');
  const addEl = () => rail.querySelector('[data-route-rail-trip-notes-add]');
  const editEl = () => rail.querySelector('[data-route-rail-trip-notes-edit]');
  const reportSheet = document.getElementById('report-sheet');

  /**
   * A trip's feature, as trips:route_geojson answers it for someone on it.
   *
   * @param {object} props
   * @returns {object}
   */
  function trip(props) {
    return feature({ uuid: undefined, trip_uuid: TRIP, bounds: BOUNDS, ...props });
  }

  /** @returns {Array<string>} Each `snowdesk:trip-panel-return`'s trip. */
  function watchReturns() {
    const returns = [];
    document.addEventListener('snowdesk:trip-panel-return', (event) => {
      returns.push(event.detail.trip);
    });
    return returns;
  }

  beforeEach(() => {
    vi.useFakeTimers();
    reportSheet.hidden = true;
  });

  afterEach(() => {
    vi.useRealTimers();
    delete window.pwaReportSheet;
    window.pwaRouteRail.close();
  });

  it("shows the organiser's plan Add observation beside Add trip notes", () => {
    window.pwaRouteRail.open(trip({ urls: { notes: NOTES } }));

    expect(observeEl().hidden).toBe(false);
    expect(addEl().hidden).toBe(false);
    expect(observeEl().parentElement).toBe(addEl().parentElement);
  });

  it('shows a participant Add observation but no trip notes', () => {
    window.pwaRouteRail.open(trip({ trip_kind: 'tour', urls: { plan: '/trips/new/' } }));

    expect(rail.querySelector('[data-route-rail-trip-notes]').hidden).toBe(false);
    expect(observeEl().hidden).toBe(false);
    expect(addEl().hidden).toBe(true);
    expect(editEl().hidden).toBe(true);
  });

  it('shows neither on a route, nor for a link-holder', () => {
    window.pwaRouteRail.open(feature());
    expect(observeEl().hidden).toBe(true);

    window.pwaRouteRail.open(trip({ trip_uuid: undefined }));
    expect(observeEl().hidden).toBe(true);
  });

  it('opens the report flow with the trip and its frame, the panel closed', () => {
    const openForm = vi.fn();
    window.pwaReportSheet = { openForm };
    window.pwaRouteRail.open(trip({ trip_kind: 'tour' }));

    observeEl().querySelector('button').click();
    vi.runAllTimers();

    expect(window.pwaRouteRail.isOpen()).toBe(false);
    expect(openForm).toHaveBeenCalledTimes(1);
    const options = openForm.mock.calls[0][0];
    expect(options.trip).toBe(TRIP);
    expect(options.frame).toEqual(BOUNDS);
    expect(typeof options.onCancel).toBe('function');
  });

  it('reads JSON-encoded bounds, as MapLibre hands them back', () => {
    const openForm = vi.fn();
    window.pwaReportSheet = { openForm };
    window.pwaRouteRail.open(trip({ bounds: JSON.stringify(BOUNDS) }));

    window.pwaRouteRail.addObservation();
    vi.runAllTimers();

    expect(openForm.mock.calls[0][0].frame).toEqual(BOUNDS);
  });

  it('comes back to the panel when the placing is cancelled', () => {
    const returns = watchReturns();
    const openForm = vi.fn();
    window.pwaReportSheet = { openForm };
    window.pwaRouteRail.open(trip({}));

    window.pwaRouteRail.addObservation();
    vi.runAllTimers();
    openForm.mock.calls[0][0].onCancel();

    expect(returns).toEqual([TRIP]);
  });

  it('comes back to the panel when the report sheet closes, once', async () => {
    vi.useRealTimers();
    const returns = watchReturns();
    window.pwaReportSheet = { openForm: vi.fn() };
    window.pwaRouteRail.open(trip({}));

    window.pwaRouteRail.addObservation();
    await new Promise((resolve) => setTimeout(resolve, 0));
    reportSheet.hidden = false;
    await Promise.resolve();
    expect(returns).toEqual([]);
    reportSheet.hidden = true;
    await Promise.resolve();
    reportSheet.hidden = false;
    reportSheet.hidden = true;
    await Promise.resolve();

    expect(returns).toEqual([TRIP]);
  });

  it('does nothing with no report flow on the page', () => {
    window.pwaRouteRail.open(trip({}));

    expect(window.pwaRouteRail.addObservation()).toBe(false);
    expect(window.pwaRouteRail.isOpen()).toBe(true);
  });
});


describe('the link row (SNOW-1568)', () => {
  const link = () => rail.querySelector('[data-route-rail-link]');

  afterEach(() => {
    delete window.pwaTripOpener;
  });

  it('says "Skied on <day>" on a skied route and links its trip', () => {
    window.pwaRouteRail.open(
      feature({ provenance: { kind: 'skied', day: 'Fri 13 Mar' }, skied_on_trip: 'trip-1' }),
    );

    expect(link().hidden).toBe(false);
    expect(link().textContent).toBe('Skied on Fri 13 Mar');
    expect(link().getAttribute('href')).toBe('?trip=trip-1');
    expect(document.getElementById('route-rail-eyebrow').textContent).toBe(
      'Route · Skied Fri 13 Mar',
    );
  });

  it('opens the trip in place through the trip opener', () => {
    const open = vi.fn(() => Promise.resolve(true));
    window.pwaTripOpener = { open };
    window.pwaRouteRail.open(
      feature({ provenance: { kind: 'skied', day: 'Fri 13 Mar' }, skied_on_trip: 'trip-1' }),
    );

    const click = new MouseEvent('click', { bubbles: true, cancelable: true });
    link().dispatchEvent(click);

    expect(open).toHaveBeenCalledWith('trip-1');
    expect(click.defaultPrevented).toBe(true);
  });

  it('says "The route" on a trip with a saved route', () => {
    window.pwaRouteRail.open(
      feature({
        uuid: undefined,
        trip_label: 'Trip · Fri 13 Mar',
        saved_route_url: '/map/?route=r-1',
      }),
    );

    expect(link().hidden).toBe(false);
    expect(link().textContent).toBe('The route');
    expect(link().getAttribute('href')).toBe('/map/?route=r-1');
  });

  it('is hidden on any other route', () => {
    window.pwaRouteRail.open(feature({ provenance: { kind: 'uploaded' } }));

    expect(link().hidden).toBe(true);
    expect(document.getElementById('route-rail-eyebrow').textContent).toBe('Route · Uploaded');
  });
});

describe('the day\'s risk marks (SNOW-1723)', () => {
  let classes = [];
  const bands = () => Array.from(rail.querySelectorAll('.route-rail-risk')).map((el) => el.dataset.risk);

  beforeEach(() => {
    classes = new Array(24).fill(null).fill('high', 2, 5).fill('elevated', 5, 9);
    window.pwaRouteRisk = { classesFor: (uuid) => (uuid === UUID ? classes : []) };
  });
  afterEach(() => { delete window.pwaRouteRisk; });

  it('draws the open route\'s, and leaves its figures as they were: no total', () => {
    window.pwaRouteRail.open(feature());
    expect(bands()).toEqual(['high', 'elevated']);
    const marked = [meta.textContent, rail.textContent];
    window.pwaRouteRail.close();
    classes = [];
    window.pwaRouteRail.open(feature());
    expect(bands()).toEqual([]);
    expect([meta.textContent, rail.textContent]).toEqual(marked);
  });

  it('redraws when the day changes, and keeps the placed point', () => {
    layOutLane();
    window.pwaRouteRail.open(feature());
    window.pwaRouteRail.cursor().setIndex(7);
    const x = lane.querySelector('[data-route-rail-cursor]').getAttribute('x1');
    classes = new Array(24).fill(null).fill('elevated', 0, 3);
    document.dispatchEvent(new CustomEvent('snowdesk:route-risk-changed'));
    expect(bands()).toEqual(['elevated']);
    expect(lane.querySelector('[data-route-rail-cursor]').getAttribute('x1')).toBe(x);
    expect(readout.hidden).toBe(false);
    expect(window.pwaRouteRail.cursor().state().index).toBe(7);
  });

  it('draws none for a pending share, for classes of another line, or once closed', () => {
    window.pwaRouteRail.open(feature({ uuid: undefined, token: 'abc', pending: true }));
    expect(bands()).toEqual([]);
    classes = ['high'];
    window.pwaRouteRail.open(feature());
    expect(bands()).toEqual([]);
    window.pwaRouteRail.close();
    document.dispatchEvent(new CustomEvent('snowdesk:route-risk-changed'));
    expect(rail.hidden).toBe(true);
  });
});
