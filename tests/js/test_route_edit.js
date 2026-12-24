/*
 * tests/js/test_route_edit.js — removing a route's start or its end
 * (static/js/route_edit.js and its wiring in static/js/route_rail.js,
 * SNOW-1536).
 *
 * The menu's Edit route opens the edit panel in the route panel's place,
 * the cut at the placed point and the side nearer it, and clears the
 * point. The lane draws the removed part, the handle and the changeovers;
 * a press and a document-level drag move the cut, which snaps within
 * 150 m of a changeover, filling the handle, naming the changeover and
 * ticking a phone once per snap. A tap on the route's line moves the cut
 * too. The table and the button say what goes. Removing posts the side
 * and the cut, announces the edited Feature and the change, and toasts
 * with an Undo that posts the window back. Restore original shows only
 * for an edited route and posts routes:restore. Offline, the menu's two
 * items and the Remove button are disabled. Cancel, the ×, Escape and
 * closing the route all end the edit. The map draws the removed part as
 * its own dashed line.
 *
 * SNOW-1562: a tour cuts, restores and undoes through the URLs its
 * feature carries, and a participant, given none, is offered neither.
 *
 * The markup is the hooks of templates/includes/_route_rail.html and
 * _route_edit_panel.html; tests/public/test_route_rail.py holds the
 * partials to them.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import '../../static/js/route_cursor_core.js';
import '../../static/js/elevation_profile_core.js';
import '../../static/js/route_rail_core.js';
import '../../static/js/route_lifts_core.js';
import '../../static/js/route_profile.js';
import '../../static/js/route_edit_core.js';

const UUID = '11111111-2222-3333-4444-555555555555';
const NIL = '00000000-0000-0000-0000-000000000000';

const PROFILE = `
  <div class="relative">
    <svg data-route-rail-lane></svg>
    <div data-route-rail-readout hidden>
      <span data-route-rail-dot></span>
      <span data-route-rail-elevation></span>
      <span data-route-rail-distance></span>
    </div>
  </div>
  <div data-route-rail-ticks></div>`;

document.body.innerHTML = `
  <div id="map">
    <section id="route-rail" data-route-rail hidden>
      <div data-row-renameable>
        <span data-row-label data-route-rail-name></span>
        <p data-route-rail-meta></p>
        <ul role="menu">
          <li data-route-rail-owner><button role="menuitem" data-route-rail-edit>Edit route</button></li>
          <li data-route-rail-owner data-route-rail-edited>
            <button role="menuitem" data-route-rail-restore>Restore original</button>
          </li>
        </ul>
        <div data-route-rail-claim hidden></div>
      </div>
      <div data-route-rail-body>${PROFILE}</div>
      <div data-route-edit hidden
           data-route-edit-url-template="/routes/${NIL}/edit/"
           data-route-restore-url-template="/routes/${NIL}/restore/">
        <h2 data-route-edit-name></h2>
        <button type="button" data-route-edit-cancel>×</button>
        <input type="radio" name="route-edit-side" value="start" checked>
        <input type="radio" name="route-edit-side" value="end">
        <div data-sheet-no-drag>${PROFILE}</div>
        <span data-route-edit-hint>Drag the cut</span>
        <span data-route-edit-snap hidden><span data-route-edit-snap-text></span></span>
        <table><tbody>
          <tr data-route-edit-row="removing">
            <td data-route-edit-figure="distance"></td>
            <td data-route-edit-figure="ascent"></td>
            <td data-route-edit-figure="descent"></td>
          </tr>
          <tr data-route-edit-row="keeping">
            <td data-route-edit-figure="distance"></td>
            <td data-route-edit-figure="ascent"></td>
            <td data-route-edit-figure="descent"></td>
          </tr>
        </tbody></table>
        <button type="button" data-action="route-edit-cancel">Cancel</button>
        <button type="button" data-action="route-edit-apply">Remove</button>
      </div>
      <form data-route-rail-csrf hidden>
        <input type="hidden" name="csrfmiddlewaretoken" value="tok">
      </form>
    </section>
  </div>
`;

window.ResizeObserver = class {
  observe() {}

  disconnect() {}
};

await import('../../static/js/route_rail.js');
await import('../../static/js/route_edit.js');

const rail = document.getElementById('route-rail');
const panel = rail.querySelector('[data-route-edit]');
const editLane = panel.querySelector('[data-route-rail-lane]');
const holder = editLane.parentElement;
const applyButton = panel.querySelector('[data-action="route-edit-apply"]');
const snapChip = panel.querySelector('[data-route-edit-snap]');

/**
 * A 40-segment route over 1 km: a climb over segments 0–9, a descent over
 * 10–29 and a climb again over 30–39. 41 points along a parallel, 25 m
 * apart — one terrain stride each, as the walk would place its boundaries.
 *
 * @param {object} [overrides]
 * @returns {object}
 */
function feature(overrides = {}) {
  const coordinates = Array.from({ length: 41 }, (_, i) => [
    7.4 + i * 0.000324,
    46.1,
    i <= 10 ? 1500 + i * 10 : i <= 30 ? 1600 - (i - 10) * 10 : 1400 + (i - 30) * 10,
  ]);
  return {
    type: 'Feature',
    geometry: { type: 'LineString', coordinates },
    properties: {
      uuid: UUID,
      name: 'Mont Fort',
      distance_m: 1000,
      ascent_m: 200,
      descent_m: 200,
      edited: false,
      slope: { points: [], angles: new Array(40).fill(20) },
      legs: [
        { i: 1, from: 0, to: 9, climbing: true },
        { i: 2, from: 10, to: 29, climbing: false },
        { i: 3, from: 30, to: 39, climbing: true },
      ],
      ...overrides,
    },
  };
}

/** Lay the edit lane out 1000 px wide, so boundary b sits at x = 25b. */
function layOutLane() {
  vi.spyOn(editLane, 'getBoundingClientRect')
    .mockReturnValue({ left: 0, top: 0, right: 1000, bottom: 80, width: 1000, height: 80 });
}

/**
 * Fire a pointer event.
 *
 * @param {EventTarget} target
 * @param {string} type
 * @param {number} clientX
 */
function pointer(target, type, clientX) {
  const event = new MouseEvent(type, { bubbles: true, cancelable: true, clientX, button: 0 });
  Object.defineProperty(event, 'pointerId', { value: 3 });
  Object.defineProperty(event, 'isPrimary', { value: true });
  target.dispatchEvent(event);
}

/** @returns {number} The handle's share of the lane, as a percentage. */
function handleAt() {
  return parseFloat(holder.querySelector('[data-route-edit-handle]').style.left);
}

/**
 * Open the route and its edit panel.
 *
 * @param {?number} [index] The point placed first, or none.
 * @param {object} [overrides] Feature properties.
 */
function openEdit(index = null, overrides = {}) {
  window.pwaRouteRail.open(feature(overrides));
  if (index !== null) window.pwaRouteRail.cursor().setIndex(index);
  rail.querySelector('[data-route-rail-edit]').click();
  layOutLane();
}

/**
 * Answer every fetch with one JSON body.
 *
 * @param {object} body
 * @returns {import('vitest').Mock}
 */
function answer(body) {
  const fetchMock = vi.fn(() => Promise.resolve({ ok: true, json: () => Promise.resolve(body) }));
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

/** Let the promise chains run. */
async function settle() {
  for (let i = 0; i < 5; i += 1) await Promise.resolve();
}

let toasts;

beforeEach(() => {
  toasts = [];
  window.MapSheet = {
    toast: (message, options) => toasts.push({ message, options }),
  };
  window.pwaConnectivity = { isOnline: () => true };
});

afterEach(() => {
  window.pwaRouteRail.close();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  delete window.snowdeskMapState;
});

describe('opening the edit', () => {
  it('swaps the panel in, at the placed point, and clears the point', () => {
    openEdit(30);

    expect(panel.hidden).toBe(false);
    expect(rail.hasAttribute('data-route-rail-editing')).toBe(true);
    expect(window.pwaRouteEdit.active()).toBe(true);
    expect(panel.querySelector('[data-route-edit-name]').textContent).toBe('Mont Fort');
    // Nearer the end, and on the changeover 0 m away.
    expect(panel.querySelector('input[value="end"]').checked).toBe(true);
    expect(handleAt()).toBeCloseTo(75);
    expect(window.pwaRouteRail.cursor().state().index).toBeNull();
  });

  it('opens 15% along on the start with no point, snapped to a changeover near it', () => {
    openEdit();

    expect(panel.querySelector('input[value="start"]').checked).toBe(true);
    // 15% is boundary 6, 100 m from the top of the first climb.
    expect(handleAt()).toBeCloseTo(25);
  });

  it('draws the removed part, the handle and the changeovers', () => {
    openEdit();

    expect(editLane.querySelector('.route-edit-removed')).not.toBeNull();
    expect(editLane.querySelector('.route-edit-cut-line')).not.toBeNull();
    expect(holder.querySelectorAll('[data-route-edit-changeover]')).toHaveLength(2);
  });

  it('says what goes and what stays', () => {
    openEdit();

    const removing = panel.querySelector('[data-route-edit-row="removing"]');
    const keeping = panel.querySelector('[data-route-edit-row="keeping"]');
    // The cut on the top of the first climb, 250 m along.
    expect(removing.querySelector('[data-route-edit-figure="distance"]').textContent).toBe('0.3km');
    expect(keeping.querySelector('[data-route-edit-figure="distance"]').textContent).toBe('0.8km');
    expect(removing.querySelector('[data-route-edit-figure="ascent"]').textContent).toBe('100m');
    expect(removing.querySelector('[data-route-edit-figure="descent"]').textContent).toBe('0m');
    expect(keeping.querySelector('[data-route-edit-figure="descent"]').textContent).toBe('200m');
    expect(applyButton.textContent).toBe('Remove 0.3 km');
  });
});

describe('a lift ride (SNOW-1736)', () => {
  // The last climb, points 30 to 40, ridden on a chair: 100 m the skier sat.
  const RIDE = { i: 1, from: 30, to: 39, point_from: 30, point_to: 40, kind: 'chair_lift' };

  it.each([
    ['an array', [RIDE]],
    ['a JSON string', JSON.stringify([RIDE])],
  ])('leaves the ride out of the figures, read as %s', (_label, liftRanges) => {
    openEdit(null, { lift_ranges: liftRanges });

    const removing = panel.querySelector('[data-route-edit-row="removing"]');
    const keeping = panel.querySelector('[data-route-edit-row="keeping"]');
    expect(removing.querySelector('[data-route-edit-figure="ascent"]').textContent).toBe('100m');
    // Without the ride Keeping would read 100m: the chair's climb is gone.
    expect(keeping.querySelector('[data-route-edit-figure="ascent"]').textContent).toBe('0m');
    expect(keeping.querySelector('[data-route-edit-figure="descent"]').textContent).toBe('200m');
  });
});

describe('moving the cut', () => {
  it('follows a drag that leaves the lane, until the pointer lifts', () => {
    openEdit();

    pointer(holder, 'pointerdown', 500);
    expect(handleAt()).toBeCloseTo(50);
    pointer(document, 'pointermove', 525);
    expect(handleAt()).toBeCloseTo(52.5);
    pointer(document, 'pointerup', 525);
    pointer(document, 'pointermove', 600);
    expect(handleAt()).toBeCloseTo(52.5);
  });

  it('snaps within 150 m of a changeover, and ticks once per snap', () => {
    const vibrate = vi.fn();
    Object.defineProperty(navigator, 'vibrate', { value: vibrate, configurable: true });
    openEdit(20);
    expect(snapChip.hidden).toBe(true);

    pointer(holder, 'pointerdown', 700);
    pointer(document, 'pointermove', 725);

    expect(handleAt()).toBeCloseTo(75);
    expect(holder.querySelector('[data-route-edit-handle]').hasAttribute('data-snapped')).toBe(true);
    expect(snapChip.hidden).toBe(false);
    expect(snapChip.textContent.trim()).toBe('Snapped to the bottom of the descent');
    expect(vibrate).toHaveBeenCalledTimes(1);
    expect(vibrate).toHaveBeenCalledWith(10);
    delete navigator.vibrate;
  });

  it('follows every move of a long drag, not just the first', () => {
    openEdit();

    pointer(holder, 'pointerdown', 500);
    // Every stop is a boundary (2.5% apart) over 150 m from a changeover
    // (25% and 75%), so none snaps.
    for (const x of [525, 575, 475, 450]) {
      pointer(document, 'pointermove', x);
      expect(handleAt()).toBeCloseTo(x / 10);
    }
    pointer(document, 'pointerup', 450);

    expect(handleAt()).toBeCloseTo(45);
  });

  it('ticks once while it stays snapped, and again on the next snap', () => {
    const vibrate = vi.fn();
    Object.defineProperty(navigator, 'vibrate', { value: vibrate, configurable: true });
    openEdit(20);

    pointer(holder, 'pointerdown', 700);
    for (const x of [725, 730, 735, 720]) pointer(document, 'pointermove', x);
    expect(vibrate).toHaveBeenCalledTimes(1);

    pointer(document, 'pointermove', 500);
    pointer(document, 'pointermove', 725);
    pointer(document, 'pointerup', 725);

    expect(vibrate).toHaveBeenCalledTimes(2);
    delete navigator.vibrate;
  });

  it('moves freely away from a changeover, with the hint back', () => {
    openEdit();

    pointer(holder, 'pointerdown', 500);

    expect(handleAt()).toBeCloseTo(50);
    expect(snapChip.hidden).toBe(true);
    expect(panel.querySelector('[data-route-edit-hint]').hidden).toBe(false);
  });

  it('moves to a segment tapped on the route’s line', () => {
    openEdit();

    window.pwaRouteEdit.moveCutToIndex(20);

    expect(handleAt()).toBeCloseTo(50);
  });

  it('keeps the cut and redraws the other side on the toggle', () => {
    openEdit();
    window.pwaRouteEdit.moveCutToIndex(20);
    const end = panel.querySelector('input[value="end"]');

    end.checked = true;
    end.dispatchEvent(new Event('change', { bubbles: true }));

    const keeping = panel.querySelector('[data-route-edit-row="keeping"]');
    expect(keeping.querySelector('[data-route-edit-figure="distance"]').textContent).toBe('0.5km');
  });
});

describe('removing', () => {
  it('posts the side and the cut, then announces the edited route', async () => {
    const edited = feature({ edited: true, distance_m: 850 });
    const fetchMock = answer({ ...edited, previous_kept: [0, 1000] });
    const announced = [];
    document.addEventListener('snowdesk:route-edited', (e) => announced.push(e.detail.feature), {
      once: true,
    });
    const changed = [];
    document.addEventListener('snowdesk:routes-changed', (e) => changed.push(e.detail), {
      once: true,
    });
    openEdit();
    window.pwaRouteEdit.moveCutToIndex(20);

    applyButton.click();
    await settle();

    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe(`/routes/${UUID}/edit/`);
    expect(init.headers['X-CSRFToken']).toBe('tok');
    expect(JSON.parse(init.body)).toEqual({ side: 'start', cut_m: 500 });
    expect(window.pwaRouteEdit.active()).toBe(false);
    expect(announced[0].properties.distance_m).toBe(850);
    expect(announced[0].previous_kept).toBeUndefined();
    expect(changed).toEqual([{ edited: true }]);
    expect(toasts.at(-1).message).toBe('Start removed');
    expect(toasts.at(-1).options.action.label).toBe('Undo');
  });

  it('undoes from the toast by posting the window back', async () => {
    const fetchMock = answer({ ...feature({ edited: true }), previous_kept: [0, 1000] });
    openEdit(30);
    applyButton.click();
    await settle();

    toasts.at(-1).options.action.onPress();
    await settle();

    const [url, init] = fetchMock.mock.calls[1];
    expect(url).toBe(`/routes/${UUID}/edit/`);
    expect(JSON.parse(init.body)).toEqual({ kept: [0, 1000] });
  });

  it('undoes with the marks the line had, when the answer carries them (SNOW-1741)', async () => {
    const marks = { lifts_added: [[100, 300, null]], lifts_removed: [], joins: [] };
    const fetchMock = answer({
      ...feature({ edited: true }),
      previous_kept: [0, 1000],
      previous_marks: marks,
    });
    openEdit(30);
    applyButton.click();
    await settle();

    toasts.at(-1).options.action.onPress();
    await settle();

    expect(JSON.parse(fetchMock.mock.calls[1][1].body)).toEqual({ kept: [0, 1000], marks });
  });

  it('keeps the panel open and says so when the edit fails', async () => {
    vi.stubGlobal('fetch', vi.fn(() => Promise.resolve({ ok: false, status: 400 })));
    openEdit();

    applyButton.click();
    await settle();

    expect(window.pwaRouteEdit.active()).toBe(true);
    expect(applyButton.disabled).toBe(false);
    expect(toasts.at(-1).message).toBe("That edit couldn't be saved. Try again.");
  });

  it('cannot remove offline', () => {
    window.pwaConnectivity = { isOnline: () => false };
    window.pwaRouteRail.open(feature());

    expect(rail.querySelector('[data-route-rail-edit]').disabled).toBe(true);
    expect(rail.querySelector('[data-route-rail-restore]').disabled).toBe(true);
  });

  it('greys Remove out when the connection drops mid-edit', () => {
    openEdit();
    window.pwaConnectivity = { isOnline: () => false };

    document.dispatchEvent(new CustomEvent('snowdesk:connectivity-changed'));

    expect(applyButton.disabled).toBe(true);
  });
});

describe('restore original', () => {
  it('shows only for an edited route', () => {
    window.pwaRouteRail.open(feature());
    expect(rail.querySelector('[data-route-rail-edited]').hidden).toBe(true);

    window.pwaRouteRail.open(feature({ edited: true }));
    expect(rail.querySelector('[data-route-rail-edited]').hidden).toBe(false);
  });

  it('keeps Restore original in the menu after a Restore', async () => {
    answer({ ...feature({ edited: true }), previous_kept: [100, 900] });
    let announced = null;
    const listener = (event) => { announced = event.detail.feature; };
    document.addEventListener('snowdesk:route-edited', listener);
    window.pwaRouteRail.open(feature({ edited: true }));

    rail.querySelector('[data-route-rail-restore]').click();
    await settle();
    document.removeEventListener('snowdesk:route-edited', listener);
    // map.js reopens the panel on the answered route.
    window.pwaRouteRail.open(announced);

    expect(rail.querySelector('[data-route-rail-edited]').hidden).toBe(false);
  });

  it('posts the restore and toasts with an Undo', async () => {
    // The server keeps the original after a Restore, so the route stays edited.
    const fetchMock = answer({ ...feature({ edited: true }), previous_kept: [100, 900] });
    window.pwaRouteRail.open(feature({ edited: true }));

    rail.querySelector('[data-route-rail-restore]').click();
    await settle();

    expect(fetchMock.mock.calls[0][0]).toBe(`/routes/${UUID}/restore/`);
    expect(toasts.at(-1).message).toBe('Original route restored');
    toasts.at(-1).options.action.onPress();
    await settle();
    expect(JSON.parse(fetchMock.mock.calls[1][1].body)).toEqual({ kept: [100, 900] });
  });

  it("undoes a restore with the recording's marks (SNOW-1741)", async () => {
    const marks = { lifts_added: [], lifts_removed: [[200, 400]], joins: [600] };
    const fetchMock = answer({
      ...feature({ edited: true }),
      previous_kept: [[100, 900]],
      previous_marks: marks,
    });
    window.pwaRouteRail.open(feature({ edited: true }));

    rail.querySelector('[data-route-rail-restore]').click();
    await settle();
    toasts.at(-1).options.action.onPress();
    await settle();

    expect(JSON.parse(fetchMock.mock.calls[1][1].body)).toEqual({ kept: [[100, 900]], marks });
  });
});

describe('ending the edit', () => {
  it.each([
    ['Cancel', () => panel.querySelector('[data-action="route-edit-cancel"]').click()],
    ['the ×', () => panel.querySelector('[data-route-edit-cancel]').click()],
    ['Escape', () => document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))],
  ])('%s gives the panel back and keeps the route open', (_name, end) => {
    openEdit();

    end();

    expect(window.pwaRouteEdit.active()).toBe(false);
    expect(panel.hidden).toBe(true);
    expect(rail.hasAttribute('data-route-rail-editing')).toBe(false);
    expect(window.pwaRouteRail.isOpen()).toBe(true);
  });

  it('closing the route cancels the edit', () => {
    openEdit();

    window.pwaRouteRail.close();

    expect(window.pwaRouteEdit.active()).toBe(false);
  });
});

describe('the map', () => {
  it('draws the removed part as a dashed line, and clears it', () => {
    let data = null;
    const map = {
      getSource: vi.fn(() => (data ? { setData: (next) => { data = next; } } : null)),
      addSource: vi.fn((_id, spec) => { data = spec.data; }),
      addLayer: vi.fn(),
    };
    window.snowdeskMapState = { map };

    openEdit();

    expect(map.addLayer.mock.calls[0][0].paint['line-dasharray']).toEqual([1, 1.6]);
    expect(data.features).toHaveLength(1);
    expect(data.features[0].geometry.coordinates[0]).toEqual([7.4, 46.1]);

    window.pwaRouteEdit.cancel();
    expect(data.features).toHaveLength(0);
  });
});

describe('a tour (SNOW-1562)', () => {
  const TOUR = 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee';
  const URLS = {
    plan: `/trips/new/?trip=${TOUR}`,
    edit: `/trips/${TOUR}/edit-route/`,
    restore: `/trips/${TOUR}/restore-route/`,
  };

  /**
   * A tour's route Feature: no uuid, and the URLs its panel calls.
   *
   * @param {object} [overrides]
   * @returns {object}
   */
  function tour(overrides = {}) {
    return feature({ uuid: undefined, trip_kind: 'tour', urls: URLS, ...overrides });
  }

  it('cuts through the tour\'s own edit URL, and undoes through it', async () => {
    const fetchMock = answer({ ...tour({ edited: true }), previous_kept: [0, 1000] });
    window.pwaRouteRail.open(tour());
    rail.querySelector('[data-route-rail-edit]').click();
    layOutLane();
    window.pwaRouteEdit.moveCutToIndex(20);

    applyButton.click();
    await settle();
    toasts.at(-1).options.action.onPress();
    await settle();

    expect(fetchMock.mock.calls[0][0]).toBe(URLS.edit);
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({ side: 'start', cut_m: 500 });
    expect(fetchMock.mock.calls[1][0]).toBe(URLS.edit);
    expect(JSON.parse(fetchMock.mock.calls[1][1].body)).toEqual({ kept: [0, 1000] });
  });

  it('restores through the tour\'s own URL, and undoes through its edit URL', async () => {
    const fetchMock = answer({ ...tour({ edited: true }), previous_kept: [100, 900] });
    window.pwaRouteRail.open(tour({ edited: true }));

    rail.querySelector('[data-route-rail-restore]').click();
    await settle();
    toasts.at(-1).options.action.onPress();
    await settle();

    expect(fetchMock.mock.calls[0][0]).toBe(URLS.restore);
    expect(fetchMock.mock.calls[1][0]).toBe(URLS.edit);
  });

  it('offers a participant, with no edit URL, neither item', () => {
    window.pwaRouteRail.open(tour({ edited: true, urls: { plan: URLS.plan } }));

    expect(rail.querySelector('[data-route-rail-edit]').closest('li').hidden).toBe(true);
    expect(rail.querySelector('[data-route-rail-edited]').hidden).toBe(true);
    expect(window.pwaRouteEdit.start({ feature: tour({ urls: { plan: URLS.plan } }) })).toBe(false);
  });
});
