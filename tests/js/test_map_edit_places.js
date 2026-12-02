/*
 * tests/js/test_map_edit_places.js — the map's place review
 * (static/js/map_edit_places.js, SNOW-1616).
 *
 * jsdom, with a small fake map (sources, layers and handlers in plain
 * objects) and a stubbed fetch; MapSheet, the strings reader and the core
 * are the real ones, so the Undo toast's six seconds are map_sheet.js's own.
 *
 * What is pinned: the queue is drawn and counted at boot; a dot's tap opens
 * the sheet with the candidate's detail and Approve, Rename and Drop in that
 * order; Approve posts with the CSRF token, takes the dot off and updates
 * the counter; Rename posts the new name; Drop posts a drop; a 409 shows its
 * reason in the sheet and keeps the dot; the Undo shows for six seconds,
 * and pressing it posts the undo and puts the dot back.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import '../../static/js/map_sheet.js';
import '../../static/js/map_edit_places_core.js';

const UUID_A = '11111111-1111-4111-8111-111111111111';
const UUID_B = '22222222-2222-4222-8222-222222222222';

const MARKUP = `
  <div id="map"></div>
  <aside id="edit-places-panel"
         data-queue-url="/api/edit/places/queue/"
         data-decide-url-template="/api/edit/places/__UUID__/decide/"
         data-undo-url-template="/api/edit/places/__UUID__/undo/">
    <input type="hidden" name="csrfmiddlewaretoken" value="tok-123">
    <span id="edit-places-count">—</span>
  </aside>
  <div id="edit-place-sheet" hidden tabindex="-1" data-overlay></div>
  <template id="edit-place-sheet-template">
    <div data-edit-place>
      <div><span data-sheet-title-slot><span>—</span></span>
        <button type="button" data-action="dismiss" aria-label="Close">x</button></div>
      <div data-place-rename hidden>
        <input id="edit-place-name" data-place-name-input type="text">
        <button type="button" data-action="place-save-name">Save</button>
      </div>
      <p data-place-field="band"></p>
      <dd data-place-field="settlement"></dd>
      <dd data-place-field="region"></dd>
      <dd data-place-field="lift"></dd>
      <dd data-place-field="alt-names"></dd>
      <dd data-place-field="match"></dd>
      <p data-place-field="no-pin" hidden>No pin on the map</p>
      <p data-place-error hidden></p>
      <div>
        <button type="button" data-action="place-approve">Approve</button>
        <button type="button" data-action="place-rename">Rename</button>
        <button type="button" data-action="place-drop">Drop</button>
      </div>
    </div>
  </template>
  <template id="edit-place-strings-template">
    <span data-string="counter">%(to_review)s to review · %(approved)s approved · %(dropped)s dropped</span>
  </template>
  <div id="map-sheet-toast" class="hidden" data-overlay data-overlay-hide="class">
    <span data-toast-body></span>
    <button type="button" data-toast-action hidden></button>
  </div>`;

/** One queue feature, as GET edit_places_queue serves it. */
function feature(uuid, overrides = {}) {
  return {
    type: 'Feature',
    geometry: { type: 'Point', coordinates: [7.2, 46.2] },
    properties: {
      uuid,
      osm_id: `node/${uuid.slice(0, 4)}`,
      name: 'Bruson',
      band: 'POSSIBLE',
      band_label: 'Possibly Verbier',
      settlement: 'VILLAGE',
      settlement_label: 'Village',
      region_id: 'CH-4115',
      region_name: 'Martigny-Verbier',
      nearest_lift: 'Télécabine, 300 m',
      alt_names: ['Brusòn'],
      match_score: 40,
      matched_resort: { name: 'Verbier', slug: 'verbier', pin: null },
      ...overrides,
    },
  };
}

const QUEUE = {
  type: 'FeatureCollection',
  features: [feature(UUID_A), feature(UUID_B, { name: 'Champex', matched_resort: null, band: 'NEW' })],
  counts: { to_review: 2412, approved: 312, dropped: 307 },
};

/** A fake MapLibre map: sources, layers and handlers kept in plain objects. */
function fakeMap() {
  const sources = {};
  const layers = {};
  const handlers = {};
  return {
    sources,
    layers,
    handlers,
    on: (event, layerOrFn, fn) => {
      const key = typeof layerOrFn === 'string' ? `${event}:${layerOrFn}` : event;
      handlers[key] = fn || layerOrFn;
    },
    getSource: (id) => sources[id],
    addSource: (id, spec) => {
      sources[id] = { data: spec.data, setData: vi.fn((data) => { sources[id].data = data; }) };
    },
    getLayer: (id) => layers[id],
    addLayer: (layer) => {
      layers[layer.id] = layer;
    },
    getCanvas: () => ({ style: {} }),
    queryRenderedFeatures: vi.fn(() => []),
  };
}

/** A fetch answer. */
const answer = (status, body) => ({ ok: status >= 200 && status < 300, status, json: async () => body });

let fetchMock;
let map;

/** Boot a fresh copy over the fake map, the queue answered. */
async function boot(respond) {
  document.body.innerHTML = MARKUP;
  document.documentElement.lang = 'en-GB';
  map = fakeMap();
  window.snowdeskMapState = { ready: Promise.resolve(), map };
  fetchMock = vi.fn(async (url, options) => {
    if (url === '/api/edit/places/queue/') return answer(200, QUEUE);
    return respond(url, options);
  });
  vi.stubGlobal('fetch', fetchMock);
  vi.resetModules();
  await import('../../static/js/map_edit_places.js');
  await vi.advanceTimersByTimeAsync(0);
}

const sheet = () => document.getElementById('edit-place-sheet');
const counter = () => document.getElementById('edit-places-count').textContent;
const dotIds = () => map.sources.edit_places_dots.data.features.map((f) => f.properties.uuid);
const toast = () => document.getElementById('map-sheet-toast');
const click = (selector) => sheet().querySelector(selector).dispatchEvent(new MouseEvent('click', { bubbles: true }));

/** Tap a dot as MapLibre reports it, and let the sheet open. */
async function tapDot(uuid) {
  map.handlers['click:edit_places_dots']({ features: [{ properties: { uuid } }] });
  await vi.advanceTimersByTimeAsync(0);
}

/** The last POST: its URL, headers and body. */
function lastPost() {
  const call = fetchMock.mock.calls.filter(([, options]) => options && options.method === 'POST').at(-1);
  return { url: call[0], headers: call[1].headers, body: JSON.parse(call[1].body) };
}

const decided = (counts) => answer(200, { result: { name: 'Bruson', refused: null }, counts });

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  delete window.snowdeskMapState;
  document.body.innerHTML = '';
});

describe('boot', () => {
  it('draws the queue from z9 and fills the counter', async () => {
    await boot(() => answer(500, {}));
    expect(dotIds()).toEqual([UUID_A, UUID_B]);
    expect(map.layers.edit_places_dots.minzoom).toBe(9);
    expect(map.layers.edit_places_leaders.minzoom).toBe(9);
    expect(counter()).toBe('2,412 to review · 312 approved · 307 dropped');
  });
});

describe('the sheet', () => {
  it('claims a tap on a dot, so the region under it opens nothing', async () => {
    await boot(() => answer(500, {}));
    // The dot's own handler has run: the dispatcher's event is claimed even
    // though the reset source renders nothing under the pointer yet.
    const tap = { point: { x: 10, y: 10 }, originalEvent: new MouseEvent('click') };
    map.handlers['click:edit_places_dots']({ ...tap, features: [{ properties: { uuid: UUID_A } }] });
    expect(window.pwaEditPlaces.claims(tap)).toBe(true);
    // Elsewhere: only a rendered dot claims it.
    expect(window.pwaEditPlaces.claims({ point: { x: 400, y: 400 }, originalEvent: new MouseEvent('click') })).toBe(false);
    map.queryRenderedFeatures.mockReturnValueOnce([{ properties: { uuid: UUID_A } }]);
    expect(window.pwaEditPlaces.claims({ point: { x: 20, y: 20 }, originalEvent: new MouseEvent('click') })).toBe(true);
    expect(map.queryRenderedFeatures).toHaveBeenLastCalledWith({ x: 20, y: 20 }, { layers: ['edit_places_dots'] });
  });

  it('rings the resorts the leader lines point at, from z9', async () => {
    await boot(() => answer(500, {}));
    expect(map.layers.edit_places_resorts.minzoom).toBe(9);
    expect(map.sources.edit_places_resorts.data.type).toBe('FeatureCollection');
  });

  it('opens on a dot with its detail and three buttons', async () => {
    await boot(() => answer(500, {}));
    await tapDot(UUID_A);
    expect(sheet().hidden).toBe(false);
    expect(sheet().querySelector('[data-sheet-title-slot]').textContent.trim()).toBe('Bruson');
    const text = (name) => sheet().querySelector(`[data-place-field="${name}"]`).textContent;
    expect(text('settlement')).toBe('Village');
    expect(text('region')).toBe('Martigny-Verbier (CH-4115)');
    expect(text('lift')).toBe('Télécabine, 300 m');
    expect(text('alt-names')).toBe('Brusòn');
    expect(text('match')).toBe('Verbier, score 40');
    expect(sheet().querySelector('[data-place-field="no-pin"]').hidden).toBe(false);
    const actions = [...sheet().querySelectorAll('[data-action^="place-"]')]
      .filter((el) => !el.closest('[data-place-rename]'))
      .map((el) => el.dataset.action);
    expect(actions).toEqual(['place-approve', 'place-rename', 'place-drop']);
  });
});

describe('deciding', () => {
  it('approves with the CSRF token, takes the dot off and updates the counter', async () => {
    await boot(() => decided({ to_review: 2411, approved: 313, dropped: 307 }));
    await tapDot(UUID_A);
    click('[data-action="place-approve"]');
    await vi.advanceTimersByTimeAsync(0);
    const post = lastPost();
    expect(post.url).toBe(`/api/edit/places/${UUID_A}/decide/`);
    expect(post.headers['X-CSRFToken']).toBe('tok-123');
    expect(post.body).toEqual({ action: 'approve' });
    expect(dotIds()).toEqual([UUID_B]);
    expect(counter()).toBe('2,411 to review · 313 approved · 307 dropped');
    expect(sheet().hidden).toBe(true);
  });

  it('renames with the new name', async () => {
    await boot(() => decided({ to_review: 1, approved: 1, dropped: 0 }));
    await tapDot(UUID_A);
    click('[data-action="place-rename"]');
    expect(sheet().querySelector('[data-place-rename]').hidden).toBe(false);
    expect(sheet().querySelector('[data-sheet-title-slot]').hidden).toBe(true);
    const input = sheet().querySelector('[data-place-name-input]');
    expect(input.value).toBe('Bruson');
    input.value = '  Bruson-Dessus ';
    click('[data-action="place-save-name"]');
    await vi.advanceTimersByTimeAsync(0);
    expect(lastPost().body).toEqual({ action: 'rename', name: 'Bruson-Dessus' });
    expect(dotIds()).toEqual([UUID_B]);
  });

  it('drops', async () => {
    await boot(() => decided({ to_review: 1, approved: 0, dropped: 1 }));
    await tapDot(UUID_B);
    click('[data-action="place-drop"]');
    await vi.advanceTimersByTimeAsync(0);
    expect(lastPost()).toMatchObject({ url: `/api/edit/places/${UUID_B}/decide/`, body: { action: 'drop' } });
    expect(dotIds()).toEqual([UUID_A]);
  });

  it('shows a refusal\'s reason and keeps the dot', async () => {
    await boot(() => answer(409, { error: 'refused', reason: 'was dropped, and a dropped candidate is never listed' }));
    await tapDot(UUID_A);
    click('[data-action="place-approve"]');
    await vi.advanceTimersByTimeAsync(0);
    const error = sheet().querySelector('[data-place-error]');
    expect(error.hidden).toBe(false);
    expect(error.textContent).toBe('was dropped, and a dropped candidate is never listed');
    expect(dotIds()).toEqual([UUID_A, UUID_B]);
    expect(sheet().hidden).toBe(false);
  });
});

describe('a decision still in flight', () => {
  /** A decide answer the test releases by hand. */
  const held = () => {
    let release;
    const pending = new Promise((resolve) => { release = resolve; });
    return { pending, release: (value) => release(value) };
  };

  it('leaves the sheet of a dot tapped meanwhile open', async () => {
    const reply = held();
    await boot(() => reply.pending);
    await tapDot(UUID_A);
    click('[data-action="place-approve"]');
    await tapDot(UUID_B);
    reply.release(decided({ to_review: 1, approved: 1, dropped: 0 }));
    await vi.advanceTimersByTimeAsync(0);
    expect(dotIds()).toEqual([UUID_B]);
    expect(sheet().hidden).toBe(false);
  });

  it('tells a refusal in a toast, not on the other dot\'s sheet', async () => {
    const reply = held();
    await boot(() => reply.pending);
    await tapDot(UUID_A);
    click('[data-action="place-approve"]');
    await tapDot(UUID_B);
    reply.release(answer(409, { error: 'refused', reason: 'Bruson was dropped.' }));
    await vi.advanceTimersByTimeAsync(0);
    expect(sheet().querySelector('[data-place-error]').hidden).toBe(true);
    expect(toast().textContent).toContain('Bruson was dropped.');
  });
});

describe('undo', () => {
  const respond = (url) =>
    url.endsWith('/undo/')
      ? answer(200, { uuid: UUID_A, counts: { to_review: 2412, approved: 312, dropped: 307 } })
      : decided({ to_review: 2411, approved: 313, dropped: 307 });

  it('shows for six seconds', async () => {
    await boot(respond);
    await tapDot(UUID_A);
    click('[data-action="place-approve"]');
    await vi.advanceTimersByTimeAsync(0);
    expect(toast().classList.contains('hidden')).toBe(false);
    expect(toast().querySelector('[data-toast-body]').textContent).toBe('Bruson approved');
    const undoButton = toast().querySelector('[data-toast-action]');
    expect([undoButton.hidden, undoButton.textContent]).toEqual([false, 'Undo']);
    await vi.advanceTimersByTimeAsync(5900);
    expect(toast().classList.contains('hidden')).toBe(false);
    await vi.advanceTimersByTimeAsync(200);
    expect(toast().classList.contains('hidden')).toBe(true);
  });

  it('posts the undo and puts the dot back', async () => {
    await boot(respond);
    await tapDot(UUID_A);
    click('[data-action="place-approve"]');
    await vi.advanceTimersByTimeAsync(0);
    toast().querySelector('[data-toast-action]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.advanceTimersByTimeAsync(0);
    expect(lastPost()).toMatchObject({ url: `/api/edit/places/${UUID_A}/undo/`, headers: { 'X-CSRFToken': 'tok-123' } });
    expect(dotIds()).toEqual([UUID_A, UUID_B]);
    expect(counter()).toBe('2,412 to review · 312 approved · 307 dropped');
  });

  it('says why an undo was refused', async () => {
    await boot((url) =>
      url.endsWith('/undo/')
        ? answer(409, { error: 'refused', reason: 'Bruson is now a resort\'s pin, so it stays listed.' })
        : decided({ to_review: 2411, approved: 313, dropped: 307 }),
    );
    await tapDot(UUID_A);
    click('[data-action="place-approve"]');
    await vi.advanceTimersByTimeAsync(0);
    toast().querySelector('[data-toast-action]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.advanceTimersByTimeAsync(0);
    expect(toast().querySelector('[data-toast-body]').textContent).toBe(
      'Bruson is now a resort\'s pin, so it stays listed.',
    );
    expect(dotIds()).toEqual([UUID_B]);
  });
});
