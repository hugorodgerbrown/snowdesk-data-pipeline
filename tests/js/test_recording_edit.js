/*
 * tests/js/test_recording_edit.js — Edit recording (static/js/recording_edit.js
 * and its wiring in static/js/route_rail.js, SNOW-1741).
 *
 * The menu offers Edit recording in Edit route's place on a recording
 * alone: an uploaded route, or a trip whose feature carries `urls.legs`. It
 * opens the panel in the route panel's place and reads the day's legs; a
 * file without heights says it is not ready. A tap on a row, or on its leg
 * on the map, selects it, and the foot swaps for the selection bar. Lift,
 * Combine and Hide change the list and the map at once and post nothing;
 * a hidden row stays in the list, faint, with Show in Hide's place. Save
 * posts the kept windows and the marks, announces the edited Feature and
 * toasts with an Undo that posts the previous ones back. Cancel and Escape
 * discard everything, and Save is disabled offline. An entry point (a
 * Saved row, an upload card) opens the line's sheet and then the panel.
 *
 * Save as line (SNOW-1743) posts the selection's stretches and label to
 * the owner's save-line URL; on 201 the selection clears, the panel and
 * its pending edits stay, `snowdesk:routes-changed` fires with
 * `uploaded`, and another selection can be saved. View opens the new line
 * through pwaRouteOpener.whenReady and open even before the routes read
 * lands, opens nothing once the edit has closed, asks again about edits
 * made while it waited, and says so when it cannot; a 409 shows the routes limit and changes
 * nothing else.
 *
 * The markup is the hooks of templates/includes/_route_rail.html,
 * _route_rail_menu_items.html, _recording_edit_panel.html and
 * _recording_edit_row.html; tests/public/test_route_rail.py holds the
 * partials to them.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import '../../static/js/route_cursor_core.js';
import '../../static/js/elevation_profile_core.js';
import '../../static/js/route_rail_core.js';
import '../../static/js/route_lifts_core.js';
import '../../static/js/route_profile.js';
import '../../static/js/recording_edit_core.js';

const UUID = '11111111-2222-3333-4444-555555555555';
const NIL = '00000000-0000-0000-0000-000000000000';

document.body.innerHTML = `
  <div id="map">
    <section id="route-rail" data-route-rail hidden>
      <div data-row-renameable>
        <span data-row-label data-route-rail-name></span>
        <p data-route-rail-meta></p>
        <ul role="menu">
          <li data-route-rail-owner data-route-rail-edit-item>
            <button role="menuitem" data-route-rail-edit>Edit route</button>
          </li>
          <li data-route-rail-owner data-route-rail-recording-item>
            <button role="menuitem" data-route-rail-recording>Edit recording</button>
          </li>
          <li data-route-rail-owner data-route-rail-edited>
            <button role="menuitem" data-route-rail-restore>Restore original</button>
          </li>
        </ul>
        <div data-route-rail-claim hidden></div>
      </div>
      <div data-route-rail-body>
        <div class="relative"><svg data-route-rail-lane></svg></div>
        <div data-route-rail-ticks></div>
      </div>
      <div data-recording-edit hidden
           data-recording-legs-url-template="/routes/${NIL}/legs.json"
           data-recording-edit-url-template="/routes/${NIL}/edit/"
           data-recording-save-line-url-template="/routes/${NIL}/save-line/">
        <button type="button" data-recording-edit-cancel>×</button>
        <h2 data-recording-edit-name></h2>
        <p data-recording-edit-status hidden></p>
        <ul data-recording-edit-list></ul>
        <div data-recording-edit-foot>
          <span data-recording-edit-count></span>
          <span data-recording-edit-figures></span>
          <button type="button" data-action="recording-edit-cancel">Cancel</button>
          <button type="button" data-action="recording-edit-save">Save</button>
        </div>
        <div data-recording-edit-selection hidden>
          <span data-recording-edit-selected></span>
          <button type="button" data-action="recording-edit-clear">×</button>
          <button type="button" data-action="recording-edit-lift">
            <span data-recording-edit-label="lift">Lift</span>
            <span data-recording-edit-label="run" hidden>Run</span>
          </button>
          <button type="button" data-action="recording-edit-combine">Combine</button>
          <button type="button" data-action="recording-edit-hide">
            <span data-recording-edit-label="hide">Hide</span>
            <span data-recording-edit-label="show" hidden>Show</span>
          </button>
          <button type="button" data-action="recording-edit-save-line">Save as line</button>
        </div>
        <div data-recording-edit-notice role="status" hidden>
          <span data-recording-edit-notice-text></span>
          <span data-recording-edit-view hidden>
            <button type="button" data-action="recording-edit-view-line">View</button>
          </span>
        </div>
        <template id="recording-edit-row-template">
          <li data-recording-edit-row>
            <button type="button" data-recording-edit-pick aria-pressed="false">
              <span data-recording-edit-circle><span data-recording-edit-tick hidden>✓</span></span>
              <span data-recording-edit-glyph="climb" hidden>↑</span>
              <span data-recording-edit-glyph="descent" hidden>↓</span>
              <span data-recording-edit-glyph="lift" hidden>lift</span>
              <span data-recording-edit-glyph="hidden" hidden>eye</span>
              <span data-recording-edit-label></span>
              <span data-recording-edit-figures></span>
              <span data-recording-edit-start></span>
            </button>
          </li>
        </template>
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
await import('../../static/js/recording_edit.js');

const rail = document.getElementById('route-rail');
const panel = rail.querySelector('[data-recording-edit]');
const recordingItem = rail.querySelector('[data-route-rail-recording-item]');
const editItem = rail.querySelector('[data-route-rail-edit-item]');
const saveButton = panel.querySelector('[data-action="recording-edit-save"]');
const foot = panel.querySelector('[data-recording-edit-foot]');
const bar = panel.querySelector('[data-recording-edit-selection]');

/**
 * One piece as the server lists it.
 *
 * @param {string} kind
 * @param {number} fromM
 * @param {number} toM
 * @param {number} vertical
 * @param {object} [overrides]
 * @returns {object}
 */
function piece(kind, fromM, toM, vertical, overrides = {}) {
  return {
    kind,
    from_m: fromM,
    to_m: toM,
    distance_m: toM - fromM,
    ascent_m: kind === 'descent' ? 0 : vertical,
    descent_m: kind === 'descent' ? vertical : 0,
    vertical_m: vertical,
    start: '09:05',
    kept: true,
    line: [[7.0, 46 + fromM / 100000], [7.0, 46 + toM / 100000]],
    lift: null,
    under: [],
    ...overrides,
  };
}

/** A timed day: a descent, a climb, a descent. */
const LEGS = {
  ready: true,
  timed: true,
  edited: false,
  length_m: 3000,
  kept: [[0, 3000]],
  marks: { lifts_added: [], lifts_removed: [], joins: [] },
  pieces: [
    piece('descent', 0, 1000, 400),
    piece('climb', 1000, 2000, 300, { start: '09:20' }),
    piece('descent', 2000, 3000, 350, { start: '10:40' }),
  ],
};

/**
 * An uploaded route's Feature.
 *
 * @param {object} [overrides] Feature properties.
 * @returns {object}
 */
function feature(overrides = {}) {
  return {
    type: 'Feature',
    geometry: { type: 'LineString', coordinates: [[7.0, 46.0, 1500], [7.0, 46.03, 1100]] },
    properties: {
      uuid: UUID,
      name: 'Verbier',
      source: 'GPX',
      distance_m: 3000,
      ascent_m: 300,
      descent_m: 750,
      edited: false,
      ...overrides,
    },
  };
}

const TRIP = {
  uuid: undefined,
  trip_kind: 'tour',
  urls: { edit: '/trips/t/edit-route/', legs: '/trips/t/legs.json' },
};

/**
 * Answer fetches in turn: the legs, then each write.
 *
 * @param {...object} bodies
 * @returns {import('vitest').Mock}
 */
function answers(...bodies) {
  const queue = bodies.slice();
  const fetchMock = vi.fn(() => {
    const body = queue.length > 1 ? queue.shift() : queue[0];
    return Promise.resolve({ ok: true, json: () => Promise.resolve(body) });
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

/** Let the promise chains run. */
async function settle() {
  for (let i = 0; i < 8; i += 1) await Promise.resolve();
}

/**
 * Open the route and its panel, the legs read.
 *
 * @param {object} [overrides]
 */
async function openPanel(overrides = {}) {
  window.pwaRouteRail.open(feature(overrides));
  rail.querySelector('[data-route-rail-recording]').click();
  await settle();
}

/**
 * @param {number} index
 * @returns {HTMLElement} One row's tap target.
 */
function rowButton(index) {
  return panel.querySelector(`[data-recording-edit-row="${index}"] [data-recording-edit-pick]`);
}

/** @param {string} action */
function press(action) {
  panel.querySelector(`[data-action="recording-edit-${action}"]`).click();
}

/** @returns {Array<string>} The rows' labels. */
function labels() {
  return Array.from(panel.querySelectorAll('[data-recording-edit-list] [data-recording-edit-label]'))
    .map((el) => el.textContent);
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
  delete window.maplibregl;
  delete window.pwaRouteOpener;
  delete window.pwaTripOpener;
});

describe('the menu item', () => {
  it("takes Edit route's place on an uploaded route", () => {
    window.pwaRouteRail.open(feature());
    expect(recordingItem.hidden).toBe(false);
    expect(editItem.hidden).toBe(true);
  });

  it('is not offered on a drawn route, which keeps Edit route', () => {
    window.pwaRouteRail.open(feature({ source: 'DRAWN' }));
    expect(recordingItem.hidden).toBe(true);
    expect(editItem.hidden).toBe(false);
  });

  it('is offered on a trip by its legs URL', () => {
    window.pwaRouteRail.open(feature(TRIP));
    expect(rail.querySelector('[data-route-rail-recording]').hidden).toBe(false);
  });
});

describe('opening the panel', () => {
  it('swaps it in and lists every leg', async () => {
    const fetchMock = answers(LEGS);
    const heard = [];
    const listener = (event) => heard.push(event.detail.active);
    document.addEventListener('snowdesk:recording-edit-changed', listener);

    await openPanel();

    expect(fetchMock.mock.calls[0][0]).toBe(`/routes/${UUID}/legs.json`);
    expect(panel.hidden).toBe(false);
    expect(rail.hasAttribute('data-route-rail-editing')).toBe(true);
    expect(window.pwaRecordingEdit.active()).toBe(true);
    expect(heard).toEqual([true]);
    expect(panel.querySelector('[data-recording-edit-name]').textContent).toBe('Verbier');
    expect(labels()).toEqual(['Descent 1', 'Climb 1', 'Descent 2']);
    const second = panel.querySelector('[data-recording-edit-row="1"]');
    expect(second.querySelector('[data-recording-edit-glyph="climb"]').hidden).toBe(false);
    expect(second.querySelector('[data-recording-edit-figures]').textContent).toBe('300m · 1.0km');
    expect(second.querySelector('[data-recording-edit-start]').textContent).toBe('09:20');
    expect(panel.querySelector('[data-recording-edit-count]').textContent).toBe('2 runs · 3 legs');
    expect(foot.querySelector('[data-recording-edit-figures]').textContent).toBe('750m ↓ · 3.0km');
    expect(saveButton.disabled).toBe(true);
    document.removeEventListener('snowdesk:recording-edit-changed', listener);
  });

  it('says not ready for a file whose heights are not in yet', async () => {
    answers({ ready: false, timed: false, pieces: [], marks: LEGS.marks });
    await openPanel();

    const status = panel.querySelector('[data-recording-edit-status]');
    expect(status.hidden).toBe(false);
    expect(status.textContent).toBe('Heights not ready yet. Try again soon.');
  });

  it("reads a trip's legs from its own URL", async () => {
    const fetchMock = answers(LEGS);
    await openPanel(TRIP);
    expect(fetchMock.mock.calls[0][0]).toBe('/trips/t/legs.json');
  });
});

describe('selecting and the actions', () => {
  it('swaps the foot for the selection bar, and back', async () => {
    answers(LEGS);
    await openPanel();

    rowButton(1).click();
    rowButton(2).click();

    expect(foot.hidden).toBe(true);
    expect(bar.hidden).toBe(false);
    expect(panel.querySelector('[data-recording-edit-selected]').textContent).toBe('2 selected');
    expect(rowButton(1).getAttribute('aria-pressed')).toBe('true');

    press('clear');
    expect(foot.hidden).toBe(false);
    expect(bar.hidden).toBe(true);
  });

  it('turns a climb into a lift, and offers Run on it', async () => {
    const fetchMock = answers(LEGS);
    await openPanel();

    rowButton(1).click();
    press('lift');

    expect(labels()).toEqual(['Descent 1', 'Lift', 'Descent 2']);
    const liftRow = panel.querySelector('[data-recording-edit-row="1"]');
    expect(liftRow.querySelector('[data-recording-edit-glyph="lift"]').hidden).toBe(false);
    expect(liftRow.querySelector('[data-recording-edit-glyph="climb"]').hidden).toBe(true);
    expect(rowButton(1).hasAttribute('data-fresh')).toBe(true);
    expect(saveButton.disabled).toBe(false);
    expect(fetchMock).toHaveBeenCalledTimes(1);

    rowButton(1).click();
    const lift = panel.querySelector('[data-action="recording-edit-lift"]');
    expect(lift.querySelector('[data-recording-edit-label="run"]').hidden).toBe(false);
    expect(lift.querySelector('[data-recording-edit-label="lift"]').hidden).toBe(true);
    press('lift');
    expect(labels()).toEqual(['Descent 1', 'Climb 1', 'Descent 2']);
    expect(saveButton.disabled).toBe(true);
  });

  it('keeps a hidden row in the list, faint, with Show in Hide\'s place', async () => {
    answers(LEGS);
    await openPanel();

    rowButton(0).click();
    press('hide');

    const row = panel.querySelector('[data-recording-edit-row="0"]');
    expect(row.hasAttribute('data-hidden-leg')).toBe(true);
    expect(row.querySelector('[data-recording-edit-glyph="hidden"]').hidden).toBe(false);
    expect(row.textContent).not.toContain('hidden');
    expect(panel.querySelector('[data-recording-edit-count]').textContent)
      .toBe('1 run · 2 legs · 1 hidden');

    rowButton(0).click();
    const hide = panel.querySelector('[data-action="recording-edit-hide"]');
    expect(hide.querySelector('[data-recording-edit-label="show"]').hidden).toBe(false);
    press('hide');
    expect(panel.querySelector('[data-recording-edit-row="0"]').hasAttribute('data-hidden-leg')).toBe(false);
  });

  it('combines two descents into one run', async () => {
    answers({
      ...LEGS,
      pieces: [piece('descent', 0, 1000, 400), piece('descent', 1000, 2000, 300)],
    });
    await openPanel();

    rowButton(0).click();
    rowButton(1).click();
    expect(panel.querySelector('[data-action="recording-edit-combine"]').disabled).toBe(false);
    press('combine');

    expect(labels()).toEqual(['Descent 1']);
  });
});

describe('the map', () => {
  /**
   * A map stub holding the legs' source and layers.
   *
   * @returns {object}
   */
  function mapStub() {
    const sources = {};
    const layers = {};
    return {
      sources,
      layers,
      getSource: (id) => sources[id] || null,
      addSource: vi.fn((id, def) => { sources[id] = { data: def.data, setData: vi.fn((d) => { sources[id].data = d; }) }; }),
      getLayer: (id) => layers[id] || null,
      addLayer: vi.fn((def) => { layers[def.id] = def; }),
      setPaintProperty: vi.fn((id, property, value) => { layers[id].paint[property] = value; }),
      queryRenderedFeatures: vi.fn(() => [{ properties: { row: 2 } }]),
      project: (ll) => ({ x: ll[0], y: ll[1] }),
    };
  }

  it('draws every leg, lights the selected one and fades the rest', async () => {
    const map = mapStub();
    window.snowdeskMapState = { map };
    answers(LEGS);
    await openPanel();

    expect(Object.keys(map.layers)).toEqual([
      'recording-edit-hidden', 'recording-edit-lifts', 'recording-edit-runs',
    ]);
    expect(map.sources['recording-edit'].data.features).toHaveLength(3);

    rowButton(1).click();
    const opacity = map.layers['recording-edit-runs'].paint['line-opacity'];
    expect(Array.isArray(opacity)).toBe(true);
    expect(opacity[opacity.length - 1]).toBe(self.pwaRouteDrawingCore ? self.pwaRouteDrawingCore.SELECTION_FADE : 0.3);
  });

  it('takes a tap on a leg and selects its row', async () => {
    const map = mapStub();
    window.snowdeskMapState = { map };
    answers(LEGS);
    await openPanel();

    expect(window.pwaRecordingEdit.claims({ point: { x: 5, y: 5 } })).toBe(true);
    expect(rowButton(2).getAttribute('aria-pressed')).toBe('true');
  });

  it('claims nothing while closed', () => {
    window.snowdeskMapState = { map: mapStub() };
    expect(window.pwaRecordingEdit.claims({ point: { x: 5, y: 5 } })).toBe(false);
  });

  it('stands a draggable handle at each end of the shown legs', async () => {
    window.snowdeskMapState = { map: mapStub() };
    const placed = [];
    window.maplibregl = {
      Marker: class {
        constructor({ element, draggable }) {
          this.element = element;
          this.draggable = draggable;
        }

        setLngLat(at) { this.at = at; return this; }

        addTo() { placed.push(this); return this; }

        on() { return this; }

        remove() {}
      },
    };
    answers(LEGS);
    await openPanel();

    const last = placed.slice(-2);
    expect(last.map((m) => m.element.getAttribute('data-recording-edit-handle'))).toEqual(['start', 'end']);
    expect(last.every((m) => m.draggable)).toBe(true);
  });
});

describe('saving', () => {
  it('posts the kept windows and the marks, then toasts with an Undo', async () => {
    const previousMarks = { lifts_added: [], lifts_removed: [], joins: [] };
    const edited = {
      type: 'Feature',
      properties: { uuid: UUID, edited: true },
      previous_kept: [[0, 3000]],
      previous_marks: previousMarks,
    };
    const fetchMock = answers(LEGS, edited);
    const heard = [];
    const listener = (event) => heard.push(event.detail.feature);
    document.addEventListener('snowdesk:route-edited', listener);
    await openPanel();

    rowButton(1).click();
    press('lift');
    rowButton(2).click();
    press('hide');
    saveButton.click();
    await settle();

    const [url, init] = fetchMock.mock.calls[1];
    expect(url).toBe(`/routes/${UUID}/edit/`);
    expect(JSON.parse(init.body)).toEqual({
      kept: [[0, 2000]],
      marks: { lifts_added: [[1000, 2000, null]], lifts_removed: [], joins: [] },
    });
    expect(init.headers['X-CSRFToken']).toBe('tok');
    expect(heard[0].properties.edited).toBe(true);
    expect(heard[0].previous_marks).toBeUndefined();
    expect(window.pwaRecordingEdit.active()).toBe(false);
    expect(toasts[0].message).toBe('Recording saved');
    expect(toasts[0].options.action.label).toBe('Undo');

    toasts[0].options.action.onPress();
    await settle();
    expect(JSON.parse(fetchMock.mock.calls[2][1].body)).toEqual({
      kept: [[0, 3000]],
      marks: previousMarks,
    });
    document.removeEventListener('snowdesk:route-edited', listener);
  });

  it('says so when the recording cannot be saved', async () => {
    answers(LEGS);
    await openPanel();
    rowButton(0).click();
    press('hide');
    vi.stubGlobal('fetch', vi.fn(() => Promise.resolve({ ok: false, status: 400 })));

    saveButton.click();
    await settle();

    expect(window.pwaRecordingEdit.active()).toBe(true);
    expect(toasts[0].message).toBe("The recording couldn't be saved. Try again.");
  });

  it('disables Save offline', async () => {
    answers(LEGS);
    await openPanel();
    rowButton(0).click();
    press('hide');
    expect(saveButton.disabled).toBe(false);

    window.pwaConnectivity = { isOnline: () => false };
    document.dispatchEvent(new CustomEvent('snowdesk:connectivity-changed'));

    expect(saveButton.disabled).toBe(true);
  });
});

describe('save as line (SNOW-1743)', () => {
  const notice = () => panel.querySelector('[data-recording-edit-notice]');
  const noticeText = () => panel.querySelector('[data-recording-edit-notice-text]').textContent;
  const viewSlot = () => panel.querySelector('[data-recording-edit-view]');
  const saveLine = () => panel.querySelector('[data-action="recording-edit-save-line"]');

  /**
   * Answer the legs, then each Save as line with a status and a body.
   *
   * @param {...Array<any>} writes [status, body] pairs.
   * @returns {import('vitest').Mock}
   */
  function lineAnswers(...writes) {
    const queue = writes.slice();
    const fetchMock = vi.fn((url) => {
      if (String(url).endsWith('legs.json')) {
        return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(LEGS) });
      }
      const [status, body] = queue.length > 1 ? queue.shift() : queue[0];
      return Promise.resolve({
        ok: status < 400,
        status,
        json: () => Promise.resolve(body),
      });
    });
    vi.stubGlobal('fetch', fetchMock);
    return fetchMock;
  }

  /** @returns {Array<object>} The routes-changed details heard while `fn` ran. */
  async function hearing(fn) {
    const heard = [];
    const listener = (event) => heard.push(event.detail);
    document.addEventListener('snowdesk:routes-changed', listener);
    try {
      await fn();
    } finally {
      document.removeEventListener('snowdesk:routes-changed', listener);
    }
    return heard;
  }

  it('posts the selection as stretches and a label, nothing else', async () => {
    const fetchMock = lineAnswers([201, { uuid: 'new-line', name: 'x', bounds: [] }]);
    await openPanel();

    rowButton(0).click();
    rowButton(1).click();
    expect(saveLine().disabled).toBe(false);
    press('save-line');
    await settle();

    const [url, init] = fetchMock.mock.calls[1];
    expect(url).toBe(`/routes/${UUID}/save-line/`);
    expect(init.method).toBe('POST');
    expect(init.headers['X-CSRFToken']).toBe('tok');
    expect(JSON.parse(init.body)).toEqual({
      stretches: [[0, 2000]],
      label: 'Descent 1 – Climb 1',
    });
  });

  it("posts to a trip's own URL", async () => {
    const fetchMock = lineAnswers([201, { uuid: 'new-line' }]);
    await openPanel({ ...TRIP, urls: { ...TRIP.urls, save_line: '/trips/t/save-line/' } });

    rowButton(2).click();
    press('save-line');
    await settle();

    expect(fetchMock.mock.calls[1][0]).toBe('/trips/t/save-line/');
  });

  it('clears the selection, keeps the panel and its edits, and announces the line', async () => {
    const fetchMock = lineAnswers([201, { uuid: 'new-line' }], [201, { uuid: 'second-line' }]);
    await openPanel();
    // A pending edit: Descent 2 hidden, not saved.
    rowButton(2).click();
    press('hide');
    expect(saveButton.disabled).toBe(false);

    const heard = await hearing(async () => {
      rowButton(0).click();
      press('save-line');
      await settle();
    });

    expect(heard).toEqual([{ uploaded: true }]);
    expect(bar.hidden).toBe(true);
    expect(foot.hidden).toBe(false);
    expect(panel.hidden).toBe(false);
    expect(window.pwaRecordingEdit.active()).toBe(true);
    expect(saveButton.disabled).toBe(false);
    expect(panel.querySelector('[data-recording-edit-row="2"]').hasAttribute('data-hidden-leg')).toBe(true);
    expect(notice().hidden).toBe(false);
    expect(noticeText()).toBe('Line saved');
    expect(viewSlot().hidden).toBe(false);

    // A second selection saves another line.
    rowButton(1).click();
    press('save-line');
    await settle();
    expect(fetchMock).toHaveBeenCalledTimes(3);
    expect(JSON.parse(fetchMock.mock.calls[2][1].body).label).toBe('Climb 1');
  });

  it('is disabled for a selection of no shown leg, and offline', async () => {
    lineAnswers([201, { uuid: 'x' }]);
    await openPanel();
    rowButton(0).click();
    press('hide');
    rowButton(0).click();
    expect(saveLine().disabled).toBe(true);

    rowButton(0).click();
    rowButton(1).click();
    expect(saveLine().disabled).toBe(false);
    window.pwaConnectivity = { isOnline: () => false };
    document.dispatchEvent(new CustomEvent('snowdesk:connectivity-changed'));
    expect(saveLine().disabled).toBe(true);
  });

  it('opens the line with View even before the routes read lands', async () => {
    lineAnswers([201, { uuid: 'new-line' }]);
    let land;
    const whenReady = vi.fn(() => new Promise((resolve) => { land = resolve; }));
    const open = vi.fn(() => true);
    window.pwaRouteOpener = { whenReady, open };
    await openPanel();
    rowButton(0).click();
    press('save-line');
    await settle();

    press('view-line');
    expect(whenReady).toHaveBeenCalledWith('new-line');
    expect(open).not.toHaveBeenCalled();
    expect(window.pwaRecordingEdit.active()).toBe(true);
    land(true);
    await settle();

    expect(open).toHaveBeenCalledWith('new-line', { frame: true });
    expect(window.pwaRecordingEdit.active()).toBe(false);
  });

  it('asks before View leaves edits not saved, and stays if refused', async () => {
    lineAnswers([201, { uuid: 'new-line' }]);
    const whenReady = vi.fn(() => Promise.resolve(true));
    const open = vi.fn(() => true);
    window.pwaRouteOpener = { whenReady, open };
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
    await openPanel();
    rowButton(2).click();
    press('hide');
    rowButton(0).click();
    press('save-line');
    await settle();

    press('view-line');
    await settle();

    expect(confirm).toHaveBeenCalledTimes(1);
    expect(whenReady).not.toHaveBeenCalled();
    expect(open).not.toHaveBeenCalled();
    expect(window.pwaRecordingEdit.active()).toBe(true);
  });

  it('opens nothing when the edit is cancelled while View waits', async () => {
    lineAnswers([201, { uuid: 'new-line' }]);
    let land;
    const open = vi.fn(() => true);
    window.pwaRouteOpener = {
      whenReady: vi.fn(() => new Promise((resolve) => { land = resolve; })),
      open,
    };
    await openPanel();
    rowButton(0).click();
    press('save-line');
    await settle();

    press('view-line');
    window.pwaRecordingEdit.cancel();
    land(true);
    await settle();

    expect(open).not.toHaveBeenCalled();
  });

  it('asks again about edits made while View waits, and stays if refused', async () => {
    lineAnswers([201, { uuid: 'new-line' }]);
    let land;
    const open = vi.fn(() => true);
    window.pwaRouteOpener = {
      whenReady: vi.fn(() => new Promise((resolve) => { land = resolve; })),
      open,
    };
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
    await openPanel();
    rowButton(0).click();
    press('save-line');
    await settle();

    // No pending edit at the press, so View does not ask yet.
    press('view-line');
    expect(confirm).not.toHaveBeenCalled();
    // An edit made while the routes read is under way.
    rowButton(2).click();
    press('hide');
    land(true);
    await settle();

    expect(confirm).toHaveBeenCalledTimes(1);
    expect(open).not.toHaveBeenCalled();
    expect(window.pwaRecordingEdit.active()).toBe(true);
    expect(panel.querySelector('[data-recording-edit-row="2"]').hasAttribute('data-hidden-leg')).toBe(true);
  });

  it('says so when the line cannot be opened', async () => {
    lineAnswers([201, { uuid: 'new-line' }]);
    const open = vi.fn(() => true);
    window.pwaRouteOpener = { whenReady: vi.fn(() => Promise.resolve(false)), open };
    await openPanel();
    rowButton(0).click();
    press('save-line');
    await settle();

    press('view-line');
    await settle();

    expect(open).not.toHaveBeenCalled();
    expect(window.pwaRecordingEdit.active()).toBe(true);
    expect(noticeText()).toBe("The line couldn't be opened yet. Try again.");
    expect(viewSlot().hidden).toBe(false);
  });

  it('shows the routes limit on 409 and changes nothing else', async () => {
    lineAnswers([409, { error: 'route_limit_reached' }]);
    await openPanel();
    rowButton(0).click();

    const heard = await hearing(async () => {
      press('save-line');
      await settle();
    });

    expect(heard).toEqual([]);
    expect(noticeText()).toBe("You've reached your saved-route limit. Delete one to save another.");
    expect(viewSlot().hidden).toBe(true);
    expect(bar.hidden).toBe(false);
    expect(rowButton(0).getAttribute('aria-pressed')).toBe('true');
    expect(window.pwaRecordingEdit.active()).toBe(true);
  });

  it('says so when the save fails', async () => {
    lineAnswers([500, {}]);
    await openPanel();
    rowButton(0).click();
    press('save-line');
    await settle();

    expect(noticeText()).toBe("The line couldn't be saved. Try again.");
    expect(saveLine().disabled).toBe(false);
  });
});

describe('closing', () => {
  it('Cancel discards every change and posts nothing', async () => {
    const fetchMock = answers(LEGS);
    await openPanel();
    rowButton(0).click();
    press('hide');

    press('cancel');

    expect(panel.hidden).toBe(true);
    expect(rail.hasAttribute('data-route-rail-editing')).toBe(false);
    expect(fetchMock).toHaveBeenCalledTimes(1);

    await openPanel();
    expect(panel.querySelector('[data-recording-edit-row="0"]').hasAttribute('data-hidden-leg')).toBe(false);
  });

  it('Escape cancels it and keeps the route', async () => {
    answers(LEGS);
    await openPanel();

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));

    expect(window.pwaRecordingEdit.active()).toBe(false);
    expect(window.pwaRouteRail.isOpen()).toBe(true);
  });
});

describe('entry points', () => {
  /**
   * A row's link, as _route_row_menu_items.html renders it.
   *
   * @param {object} attrs
   * @returns {HTMLAnchorElement}
   */
  function link(attrs) {
    const a = document.createElement('a');
    a.href = '/map/?x=1';
    Object.entries(attrs).forEach(([key, value]) => a.setAttribute(key, value));
    document.body.appendChild(a);
    return a;
  }

  it("opens a route's sheet, then Edit recording", async () => {
    answers(LEGS);
    window.pwaRouteOpener = {
      open: vi.fn(() => window.pwaRouteRail.open(feature())),
    };
    const close = vi.fn();
    const a = link({ 'data-open-tool': 'edit', 'data-open-route': UUID });
    const event = new MouseEvent('click', { bubbles: true, cancelable: true });
    Object.defineProperty(event, 'target', { value: a });

    expect(window.pwaRecordingEdit.handleToolClick(event, close)).toBe(true);
    await settle();

    expect(event.defaultPrevented).toBe(true);
    expect(close).toHaveBeenCalled();
    expect(window.pwaRouteOpener.open).toHaveBeenCalledWith(UUID, { frame: true });
    expect(window.pwaRecordingEdit.active()).toBe(true);
    a.remove();
  });

  it('opens a trip, then Edit recording through the rail', async () => {
    answers(LEGS);
    window.pwaTripOpener = {
      open: vi.fn(() => {
        window.pwaRouteRail.open(feature(TRIP));
        return Promise.resolve(true);
      }),
    };

    const opened = await window.pwaRecordingEdit.openTool({ tool: 'edit', trip: 'trip-uuid' });

    expect(window.pwaTripOpener.open).toHaveBeenCalledWith('trip-uuid');
    expect(opened).toBe(true);
    expect(window.pwaRecordingEdit.active()).toBe(true);
  });

  it('answers false for a route this map does not hold', async () => {
    window.pwaRouteOpener = { open: vi.fn(() => false) };
    expect(await window.pwaRecordingEdit.openTool({ tool: 'edit', route: UUID })).toBe(false);
  });

  it('leaves a press elsewhere alone', () => {
    const event = new MouseEvent('click', { bubbles: true });
    Object.defineProperty(event, 'target', { value: document.body });
    expect(window.pwaRecordingEdit.handleToolClick(event)).toBe(false);
  });

  it('openTool("edit") opens Edit recording on a recording, and no other tool', () => {
    answers(LEGS);
    expect(window.pwaRouteRail.openTool('edit')).toBe(false);
    window.pwaRouteRail.open(feature());
    expect(window.pwaRouteRail.openTool('runs')).toBe(false);
    expect(window.pwaRouteRail.openTool('edit')).toBe(true);
    expect(window.pwaRecordingEdit.active()).toBe(true);
  });
});
